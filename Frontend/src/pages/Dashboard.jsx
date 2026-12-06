
import React from 'react';
import { useNavigate } from 'react-router-dom';

import StatCard from '../components/StatCard';
import JobTable from '../components/JobTable';

import {
  Server,
  Clock,
  CheckCircle2,
  Leaf,
  PlusCircle,
  ArrowUpRight,
  Zap,
  TrendingDown,
  AlertCircle,
} from 'lucide-react';

const REGION = 'CAISO_NORTH';

export default function Dashboard({
  jobs = [],
  regions = [],
  analytics = null,
  carbonForecast = [],
  currentIntensity = null,
  forecastInfo = {},
}) {
  const navigate = useNavigate();

  // ==========================================
  // JOB & ANALYTICS STATISTICS (FROM BACKEND)
  // ==========================================

  const totalJobs = analytics?.total_jobs ?? jobs.length;

  const scheduledOrPending = analytics?.scheduled_jobs ?? jobs.filter((job) =>
    ['Submitted', 'Scheduled', 'Pending', 'Waiting', 'Running'].includes(job.status)
  ).length;

  const completedJobs = analytics?.completed_jobs ?? jobs.filter(
    (job) => job.status === 'Completed'
  ).length;

  const computedCo2Saved = jobs.reduce((total, job) => {
    const saved = job.co2Saved ?? job.co2_saved;
    const baseCo2 = job.baselineCo2 ?? job.baseline_co2;
    const baseCi = job.baselineCarbonIntensity ?? job.baseline_carbon_intensity;
    if (saved === null || saved === undefined) return total;
    if (baseCo2 == null && baseCi == null) return total;
    if (baseCo2 !== null && Number(baseCo2) === 0 && Number(saved) > 0) return total;
    const val = Number(saved);
    return Number.isFinite(val) ? total + val : total;
  }, 0);

  const totalCo2Saved = (
    analytics?.co2_saved != null ? Number(analytics.co2_saved) : computedCo2Saved
  ).toFixed(2);

  const validReductionJobs = jobs.filter((j) => {
    const pct = j.co2ReductionPercent ?? j.co2_reduction_percent;
    const baseCo2 = j.baselineCo2 ?? j.baseline_co2;
    return pct !== null && pct !== undefined && baseCo2 !== null && baseCo2 !== undefined && Number(baseCo2) > 0;
  });
  const avgReductionPct = analytics?.average_reduction != null
    ? `${Number(analytics.average_reduction).toFixed(1)}%`
    : validReductionJobs.length > 0
      ? `${(validReductionJobs.reduce((sum, j) => sum + Number(j.co2ReductionPercent ?? j.co2_reduction_percent ?? 0), 0) / validReductionJobs.length).toFixed(1)}%`
      : 'Unavailable';

  const validDelayJobs = jobs.filter((j) => {
    const d = j.delayMinutes ?? j.delay_minutes;
    return d !== null && d !== undefined && Number.isFinite(Number(d));
  });
  const avgDelayText = analytics?.average_delay != null
    ? `${Number(analytics.average_delay).toFixed(1)} min`
    : validDelayJobs.length > 0
      ? `${(validDelayJobs.reduce((sum, j) => sum + Number(j.delayMinutes ?? j.delay_minutes), 0) / validDelayJobs.length).toFixed(1)} min`
      : 'Unavailable';

  const supportedRegionsCount =
    analytics?.supported_regions_count ?? (regions.length > 0 ? regions.length : null);
  const availableObjectives = Array.isArray(analytics?.available_objectives) && analytics.available_objectives.length > 0
    ? analytics.available_objectives.join(' · ')
    : 'Unavailable';

  // ==========================================
  // LIVE WATTTIME FORECAST
  // ==========================================

  const validForecast = (
    Array.isArray(carbonForecast) ? carbonForecast : []
  )
    .map((point) => {
      const raw =
        point?.carbonIntensityGramsPerKWh ?? point?.carbonIntensity;
      const intensity =
        raw !== null && raw !== undefined ? Number(raw) : NaN;
      return {
        ...point,
        intensity,
        timestamp: new Date(point?.time),
      };
    })
    .filter(
      (point) =>
        point.time &&
        Number.isFinite(point.intensity) &&
        !Number.isNaN(point.timestamp.getTime())
    )
    .filter(
      (point) => point.timestamp.getTime() + 300000 >= Date.now()
    );

  const bestSlot =
    validForecast.length > 0
      ? validForecast.reduce((best, point) =>
          point.intensity < best.intensity ? point : best
        )
      : null;

  const formatDateTime = (value) => {
    if (!value) return 'Unavailable';

    const date = new Date(value);

    if (Number.isNaN(date.getTime())) {
      return 'Unavailable';
    }

    return date.toLocaleString([], {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  };

  const hasIntensity =
    currentIntensity !== null &&
    currentIntensity !== undefined &&
    Number.isFinite(Number(currentIntensity));
  const intensity = hasIntensity ? Number(currentIntensity) : null;

  const region = forecastInfo.region || REGION;
  const source = forecastInfo.source || 'WattTime';

  // UI categories for forecast values, not universal standards.
  const getCarbonStatus = (value) => {
    if (!Number.isFinite(value)) return 'Unavailable';
    if (value <= 135) return 'Low Forecast Value';
    if (value <= 300) return 'Medium Forecast Value';
    return 'High Forecast Value';
  };

  const carbonStatus = getCarbonStatus(intensity);

  const statusClass = !hasIntensity
    ? ''
    : intensity <= 135
      ? 'status-low'
      : intensity <= 300
        ? 'status-medium'
        : 'status-high';

  // ==========================================
  // RENDER
  // ==========================================

  return (
    <div className="page-container">
      {/* PROJECT BANNER */}

      <div className="dashboard-hero-banner">
        <div className="hero-content">
          <span className="hero-badge">
            <Leaf size={14} />
            Sustainability Driven Cloud Computing
          </span>

          <h1 className="hero-title">
            Carbon-Aware Serverless Workload Scheduler
          </h1>

          <p className="hero-desc">
            Schedule deferrable workloads during lower
            forecast marginal-emissions periods while
            respecting workload deadlines.
          </p>

          <div className="hero-actions">
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => navigate('/schedule')}
            >
              <PlusCircle size={18} />
              <span>Schedule New Workload</span>
            </button>

            <button
              type="button"
              className="btn btn-outline"
              onClick={() => navigate('/carbon')}
            >
              <TrendingDown size={18} />
              <span>View Carbon Forecast</span>
            </button>
          </div>
        </div>

        {/* CLICKABLE WATTTIME FORECAST CARD */}

        <button
          type="button"
          className="hero-gauge-card"
          onClick={() => navigate('/carbon')}
          aria-label="Open WattTime carbon forecast"
          style={{
            cursor: 'pointer',
            font: 'inherit',
            color: 'inherit',
            textAlign: 'left',
            flexShrink: 0,
            alignSelf: 'center',
            width: 'auto',
            minWidth: '250px',
            maxWidth: '100%',
            border: '1px solid rgba(255,255,255,0.12)',
          }}
        >
          <div className="gauge-header">
            <Zap size={16} className="gauge-icon" />
            <span>{region} FORECAST</span>
          </div>

          <div className="gauge-value">
            {hasIntensity ? intensity.toFixed(2) : 'N/A'}

            {hasIntensity && (
              <small> gCO₂/kWh</small>
            )}
          </div>

          <div className={`gauge-badge ${statusClass}`}>
            {hasIntensity ? (
              <>
                <Leaf size={12} />
                {carbonStatus}
              </>
            ) : (
              <>
                <AlertCircle size={12} />
                Forecast Unavailable
              </>
            )}
          </div>

          <p className="gauge-footer">
            Source: {source}
          </p>

          <p className="gauge-footer font-mono">
            Lowest forecast slot:{' '}
            {bestSlot
              ? formatDateTime(bestSlot.time)
              : 'N/A'}
          </p>

          {bestSlot && (
            <p className="gauge-footer">
              {bestSlot.intensity.toFixed(2)} gCO₂/kWh
            </p>
          )}
        </button>
      </div>

      {/* JOB STATISTICS */}

      <div className="stats-grid">
        <StatCard
          title="Total Jobs"
          value={totalJobs}
          icon={Server}
          subtext="Saved workloads"
          color="blue"
        />

        <StatCard
          title="Pending / Scheduled"
          value={scheduledOrPending}
          icon={Clock}
          subtext="Waiting or scheduled"
          color="amber"
        />

        <StatCard
          title="Completed Jobs"
          value={completedJobs}
          icon={CheckCircle2}
          subtext="Successfully executed"
          color="green"
        />

        <StatCard
          title="Estimated CO₂ Saved"
          value={`${totalCo2Saved} g`}
          icon={Leaf}
          subtext="Scheduler estimates"
          color="emerald"
        />
      </div>

      {/* SYSTEM ANALYTICS HIGHLIGHTS (MODULE 13) */}
      <div className="card" style={{ marginBottom: 24, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
        <div className="card-body" style={{ display: 'flex', justifyContent: 'space-around', alignItems: 'center', flexWrap: 'wrap', gap: 16, padding: '16px 20px' }}>
          <div style={{ textAlign: 'center' }}>
            <span style={{ fontSize: 12, color: '#64748b', display: 'block' }}>Avg. Emission Reduction</span>
            <strong style={{ fontSize: 18, color: '#10b981' }}>{avgReductionPct}</strong>
          </div>
          <div style={{ width: 1, height: 32, background: '#e2e8f0' }} />
          <div style={{ textAlign: 'center' }}>
            <span style={{ fontSize: 12, color: '#64748b', display: 'block' }}>Avg. Scheduling Deferral</span>
            <strong style={{ fontSize: 18, color: '#3b82f6' }}>{avgDelayText}</strong>
          </div>
          <div style={{ width: 1, height: 32, background: '#e2e8f0' }} />
          <div style={{ textAlign: 'center' }}>
            <span style={{ fontSize: 12, color: '#64748b', display: 'block' }}>Supported Regions</span>
            <strong style={{ fontSize: 18, color: '#8b5cf6' }}>
              {supportedRegionsCount != null ? `${supportedRegionsCount} Regions` : 'Unavailable'}
            </strong>
          </div>
          <div style={{ width: 1, height: 32, background: '#e2e8f0' }} />
          <div style={{ textAlign: 'center' }}>
            <span style={{ fontSize: 12, color: '#64748b', display: 'block' }}>Optimization Objectives</span>
            <strong style={{ fontSize: 18, color: '#059669' }}>{availableObjectives}</strong>
          </div>
        </div>
      </div>

      {/* RECENT JOBS */}

      <div className="card dashboard-table-card">
        <div className="card-header">
          <div>
            <h2 className="card-title">
              Recent Workloads
            </h2>

            <p className="card-subtitle">
              Latest submitted and scheduled workloads
            </p>
          </div>

          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={() => navigate('/jobs')}
          >
            <span>View All Jobs</span>
            <ArrowUpRight size={16} />
          </button>
        </div>

        <div className="card-body">
          <JobTable
            jobs={jobs}
            limit={5}
            showDetailsButton={true}
          />
        </div>
      </div>
    </div>
  );
}
