import React, { useState } from 'react';
import CarbonChart from '../components/CarbonChart';
import {
  Leaf,
  Filter,
  Info,
  Globe,
  AlertCircle,
} from 'lucide-react';

export default function CarbonForecast({
  carbonForecast = [],
  forecastInfo = {},
  regions = [],
  forecastError = '',
  onSelectRegion = null,
}) {
  const activeRegion = forecastInfo.region || 'CAISO_NORTH';
  const [selectedRegion, setSelectedRegion] = useState(activeRegion);
  const [isLoadingRegion, setIsLoadingRegion] = useState(false);

  const points = Array.isArray(carbonForecast) ? carbonForecast : [];

  const handleRegionChange = async (event) => {
    const nextRegion = event.target.value;
    setSelectedRegion(nextRegion);
    if (onSelectRegion) {
      setIsLoadingRegion(true);
      try {
        await onSelectRegion(nextRegion);
      } finally {
        setIsLoadingRegion(false);
      }
    }
  };

  const getIntensity = (point) => {
    const raw = point?.carbonIntensityGramsPerKWh ?? point?.carbonIntensity;
    if (raw === null || raw === undefined) return null;
    const value = Number(raw);
    return Number.isFinite(value) ? value : null;
  };

  const formatTime = (value) => {
    if (!value) return 'Time unavailable';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString();
  };

  const getStatus = (intensity) => {
    if (intensity === null) return 'Unavailable';
    if (intensity <= 135) return 'Low';
    if (intensity <= 300) return 'Medium';
    return 'High';
  };

  const getStatusBadge = (status) => {
    if (status === 'Low') {
      return (
        <span className="badge-carbon status-low">
          <Leaf size={12} /> Low
        </span>
      );
    }
    if (status === 'Medium') {
      return <span className="badge-carbon status-medium">Medium</span>;
    }
    if (status === 'High') {
      return <span className="badge-carbon status-high">High</span>;
    }
    return <span className="text-muted">Unavailable</span>;
  };

  const validPoints = points.filter((point) => getIntensity(point) !== null);
  const source = forecastInfo.source || 'WattTime';
  const signalType = forecastInfo.signalType || 'co2_moer';
  const displayedRegion = forecastInfo.region || selectedRegion;

  return (
    <div className="page-container">
      <div className="page-header-block">
        <h1 className="page-title">WattTime Marginal Emissions Forecast</h1>
        <p className="page-description">
          Live forecasted marginal operating emissions rate (MOER) for supported electricity grid balancing authorities.
        </p>
      </div>

      {/* Live forecast region selector */}
      <div className="card margin-bottom-lg">
        <div className="card-body flex-between-center gap-md wrap">
          <div className="flex-center gap-sm">
            <Globe size={20} className="text-green-accent" />
            <div>
              <strong className="font-medium text-main">
                WattTime Forecast Region
              </strong>
              <div>
                <select
                  value={displayedRegion}
                  onChange={handleRegionChange}
                  disabled={isLoadingRegion}
                  className="form-select"
                  style={{ marginTop: 4 }}
                >
                  {regions.length > 0 ? (
                    regions.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name} ({r.cloud_region})
                      </option>
                    ))
                  ) : (
                    <option value={displayedRegion}>{displayedRegion}</option>
                  )}
                </select>
              </div>
            </div>
          </div>

          <div>
            <strong>Source:</strong> {source}
            {' · '}
            <strong>Signal:</strong> {signalType}
            {isLoadingRegion && ' · Loading...'}
          </div>
        </div>
      </div>

      {points.length === 0 ? (
        <div className="card margin-bottom-lg">
          <div className="card-body">
            <AlertCircle size={20} />
            <h2>Forecast Unavailable for {displayedRegion}</h2>
            <p>
              {forecastError ||
                'No live WattTime forecast points were returned for this region. Your WattTime account may only authorize specific balancing authorities (such as CAISO_NORTH).'}
            </p>
          </div>
        </div>
      ) : (
        <>
          {/* Forecast chart */}
          <div className="card margin-bottom-lg">
            <div className="card-header">
              <div className="card-title-group">
                <Leaf size={20} className="text-green-accent" />
                <h2 className="card-title">
                  Forecast Trajectory — {displayedRegion}
                </h2>
              </div>
            </div>

            <div className="card-body">
              <CarbonChart
                data={points}
                selectedRegion={displayedRegion}
              />
            </div>
          </div>

          {/* Forecast table */}
          <div className="card">
            <div className="card-header">
              <div className="card-title-group">
                <Filter size={20} className="text-green-accent" />
                <h2 className="card-title">
                  Forecast Table — {displayedRegion}
                </h2>
              </div>

              <div className="card-subtitle-badge">
                <Info size={14} />
                Display category: Low ≤ 135 gCO₂/kWh
              </div>
            </div>

            <div className="card-body">
              <p className="text-muted">
                {validPoints.length} valid forecast points
                {' · '}
                Values are forecasts, not measured actual emissions.
              </p>

              <div className="table-responsive">
                <table className="custom-table">
                  <thead>
                    <tr>
                      <th>Forecast Time</th>
                      <th>Region</th>
                      <th>MOER Forecast</th>
                      <th>Display Category</th>
                      <th>Recommendation</th>
                    </tr>
                  </thead>

                  <tbody>
                    {points.map((point, index) => {
                      const intensity = getIntensity(point);
                      const status = getStatus(intensity);
                      const isLow = status === 'Low';

                      return (
                        <tr
                          key={`${point.time || 'point'}-${index}`}
                          className={isLow ? 'table-row-highlight-green' : ''}
                        >
                          <td className="font-mono font-medium">
                            {formatTime(point.time)}
                          </td>

                          <td>{displayedRegion}</td>

                          <td className="font-medium">
                            {intensity === null ? 'Unavailable' : intensity.toFixed(2)}
                            {intensity !== null && <small> gCO₂/kWh</small>}
                          </td>

                          <td>{getStatusBadge(status)}</td>

                          <td>
                            {isLow ? (
                              <span className="text-green-accent font-medium flex-center gap-xs">
                                <Leaf size={14} />
                                Lower forecast value
                              </span>
                            ) : intensity === null ? (
                              <span className="text-muted">No valid value</span>
                            ) : (
                              <span className="text-muted">
                                Compare with other forecast slots
                              </span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
