import React, { useCallback, useEffect, useState } from 'react';
import {
  BrowserRouter as Router,
  Routes,
  Route,
} from 'react-router-dom';

import Sidebar from './components/Sidebar';
import Header from './components/Header';

import Dashboard from './pages/Dashboard';
import ScheduleWorkload from './pages/ScheduleWorkload';
import Jobs from './pages/Jobs';
import JobDetails from './pages/JobDetails';
import CarbonForecast from './pages/CarbonForecast';
import History from './pages/History';
import Settings from './pages/Settings';

import {
  getJobs,
  getCarbonForecast,
  getRegions,
  getAnalytics,
  getSettings,
  updateSettings,
  getSystemHealth,
} from './utils/api';

// --------------------------------------------------
// CONFIGURATION
// --------------------------------------------------

const DEFAULT_REGION = 'CAISO_NORTH';

// --------------------------------------------------
// FORECAST HELPERS
// --------------------------------------------------

/**
 * Select the forecast point closest to the current time
 * without using a point from the past.
 *
 * A zero value is preserved because zero may be a valid
 * value returned by the API. The backend response must
 * be checked separately if the zeros look suspicious.
 */
const getLatestForecastPoint = (forecastData, intervalSeconds = 300) => {
  if (!Array.isArray(forecastData) || forecastData.length === 0) {
    return null;
  }

  const intervalMs = (intervalSeconds || 300) * 1000;
  const now = Date.now();

  const validPoints = forecastData
    .map((point) => {
      const time = point?.time || point?.point_time || point?.timestamp;
      const rawIntensity =
        point?.carbonIntensity ??
        point?.carbonIntensityGramsPerKWh ??
        point?.value;
      if (
        rawIntensity === null ||
        rawIntensity === undefined ||
        rawIntensity === '' ||
        typeof rawIntensity === 'boolean'
      ) {
        return null;
      }
      const intensity = Number(rawIntensity);
      if (!time || !Number.isFinite(intensity) || intensity < 0) {
        return null;
      }
      const timestamp = new Date(time).getTime();
      if (Number.isNaN(timestamp)) {
        return null;
      }
      return {
        ...point,
        time,
        timestamp,
        intensity,
        carbonIntensity: intensity,
        carbonIntensityGramsPerKWh: intensity,
      };
    })
    .filter(Boolean)
    .sort((a, b) => a.timestamp - b.timestamp);

  if (validPoints.length === 0) {
    return null;
  }

  // 1. Point that covers the current active 5-minute interval
  const activePoint = validPoints.find(
    (p) => p.timestamp <= now && now < p.timestamp + intervalMs
  );
  if (activePoint) {
    return activePoint;
  }

  // 2. Nearest upcoming point
  const nextPoint = validPoints.find((p) => p.timestamp >= now);
  if (nextPoint) {
    return nextPoint;
  }

  // 3. Fallback to most recent point
  return validPoints[validPoints.length - 1];
};

// --------------------------------------------------
// NORMALIZE BACKEND JOB DATA
// --------------------------------------------------

const toFiniteOrNull = (value) => {
  if (value === null || value === undefined || value === '' || typeof value === 'boolean') {
    return null;
  }
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};

const normalizeJob = (job = {}) => ({
  ...job,

  id: job.id ?? job.job_id,
  jobId: job.jobId ?? job.job_id ?? job.id,
  job_id: job.job_id ?? job.id,

  name: job.name ?? 'Unnamed Job',
  type: job.type ?? 'Data Processing',

  estimatedRuntime:
    job.estimatedRuntime ??
    job.estimated_runtime ??
    0,

  actualRuntime: toFiniteOrNull(job.actualRuntime ?? job.actual_runtime),
  actualRuntimeSeconds: toFiniteOrNull(job.actualRuntimeSeconds ?? job.actual_runtime_seconds),

  deadline: job.deadline ?? '',

  selectedTime:
    job.selectedTime ??
    job.selected_time ??
    '',

  completionTime:
    job.completionTime ??
    job.completion_time ??
    null,

  region:
    job.region ??
    job.selectedRegion ??
    job.selected_region ??
    '',

  selectedRegion:
    job.selectedRegion ??
    job.selected_region ??
    job.region ??
    '',

  carbonIntensity: toFiniteOrNull(job.carbonIntensity ?? job.carbon_intensity),
  powerWatts: toFiniteOrNull(job.powerWatts ?? job.power_watts),
  estimatedEnergy: toFiniteOrNull(job.estimatedEnergy ?? job.estimated_energy),
  estimatedCO2: toFiniteOrNull(job.estimatedCO2 ?? job.estimated_co2),
  co2Saved: toFiniteOrNull(job.co2Saved ?? job.co2_saved),

  baselineCarbonIntensity: toFiniteOrNull(
    job.baselineCarbonIntensity ?? job.baseline_carbon_intensity
  ),
  baselineEnergy: toFiniteOrNull(job.baselineEnergy ?? job.baseline_energy),
  baselineCo2: toFiniteOrNull(job.baselineCo2 ?? job.baseline_co2),
  baselineCostUsd: toFiniteOrNull(job.baselineCostUsd ?? job.baseline_cost_usd),
  costUsd: toFiniteOrNull(job.costUsd ?? job.cost_usd),
  co2ReductionPercent: toFiniteOrNull(
    job.co2ReductionPercent ?? job.co2_reduction_percent
  ),
  delayMinutes: toFiniteOrNull(job.delayMinutes ?? job.delay_minutes),

  status: job.status ?? 'Scheduled',
  priority: job.priority ?? 'Normal',

  fileName:
    job.fileName ??
    job.file_name ??
    null,

  fileSizeBytes:
    job.fileSizeBytes != null
      ? Number(job.fileSizeBytes)
      : job.file_size_bytes != null
        ? Number(job.file_size_bytes)
        : null,

  fileType:
    job.fileType ??
    job.file_type ??
    null,

  createdAt:
    job.createdAt ??
    job.created_at ??
    '',

  completedAt:
    job.completedAt ??
    job.completed_at ??
    null,
});

// --------------------------------------------------
// MAIN APPLICATION
// --------------------------------------------------

export default function App() {
  const [jobs, setJobs] = useState([]);
  const [regions, setRegions] = useState([]);
  const [analytics, setAnalytics] = useState(null);
  const [systemHealth, setSystemHealth] = useState(null);
  const [carbonForecast, setCarbonForecast] = useState([]);
  const [forecastError, setForecastError] = useState('');
  const [currentIntensity, setCurrentIntensity] = useState(null);

  const [forecastInfo, setForecastInfo] = useState({
    region: DEFAULT_REGION,
    source: 'WattTime API V3',
    signalType: 'co2_moer',
    timestamp: null,
    intervalSeconds: 300,
    convertedUnit: 'g CO2/kWh',
  });

  const [settings, setSettings] = useState({
    defaultRegion: DEFAULT_REGION,
    carbonAware: true,
    allowRegionChange: true,
    optimizationObjective: 'Carbon',
    runtimeSafetyMargin: '10%',
    cpuCores: 2,
    memoryGb: 2,
  });

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // ------------------------------------------------
  // FORECAST NORMALIZATION HELPER
  // ------------------------------------------------

  const applyForecastResult = useCallback((forecastResult, targetRegion = DEFAULT_REGION) => {
    const forecastPoints = forecastResult?.data;
    if (!Array.isArray(forecastPoints) || forecastPoints.length === 0) {
      throw new Error(
        `WattTime returned no forecast points for ${targetRegion}. Check the backend and API response.`
      );
    }

    const latestPoint = getLatestForecastPoint(
      forecastPoints,
      forecastResult?.intervalSeconds || 300
    );

    const normalizedForecast = forecastPoints
      .map((point) => {
        const time = point?.time || point?.point_time;
        const rawIntensity =
          point?.carbonIntensity ??
          point?.carbonIntensityGramsPerKWh ??
          point?.value;
        if (
          rawIntensity === null ||
          rawIntensity === undefined ||
          rawIntensity === '' ||
          typeof rawIntensity === 'boolean'
        ) {
          return null;
        }
        const intensity = Number(rawIntensity);
        if (!time || !Number.isFinite(intensity) || intensity < 0) {
          return null;
        }
        return {
          ...point,
          time,
          carbonIntensity: intensity,
          carbonIntensityGramsPerKWh: intensity,
        };
      })
      .filter(Boolean);

    setCarbonForecast(normalizedForecast);
    setCurrentIntensity(latestPoint ? latestPoint.intensity : null);
    setForecastInfo({
      region: forecastResult.region || targetRegion,
      source: forecastResult.source || 'WattTime API V3',
      signalType: forecastResult.signalType || 'co2_moer',
      timestamp: latestPoint ? latestPoint.time : null,
      intervalSeconds: forecastResult.intervalSeconds || 300,
      convertedUnit: forecastResult.convertedUnit || 'g CO2/kWh',
    });
    setForecastError('');
  }, []);

  const loadRegionForecast = useCallback(async (regionCode = DEFAULT_REGION) => {
    try {
      const forecastResult = await getCarbonForecast(regionCode, 24);
      applyForecastResult(forecastResult, regionCode);
    } catch (err) {
      console.error(`Failed to load forecast for ${regionCode}:`, err);
      setCarbonForecast([]);
      setCurrentIntensity(null);
      setForecastInfo((prev) => ({ ...prev, region: regionCode, timestamp: null }));
      setForecastError(err?.message || `Live forecast unavailable for ${regionCode}.`);
    }
  }, [applyForecastResult]);

  // ------------------------------------------------
  // LOAD JOBS, REGIONS, SETTINGS, ANALYTICS & LIVE FORECAST
  // ------------------------------------------------

  const loadData = useCallback(async () => {
    setLoading(true);
    setError('');
    setForecastError('');

    try {
      const [jobsRes, regionsRes, settingsRes, analyticsRes, healthRes] = await Promise.all([
        getJobs(),
        getRegions().catch(() => []),
        getSettings().catch(() => null),
        getAnalytics().catch(() => null),
        getSystemHealth(true).catch((err) => ({
          success: false,
          message: err?.message || 'Backend health check failed',
          database: { connected: false },
          watttime: { configured: false, liveVerified: false, liveMessage: err?.message },
        })),
      ]);

      setJobs(Array.isArray(jobsRes) ? jobsRes.map(normalizeJob) : []);
      setRegions(Array.isArray(regionsRes) ? regionsRes : []);
      setAnalytics(analyticsRes);
      setSystemHealth(healthRes);

      const effectiveRegion = settingsRes?.defaultRegion || DEFAULT_REGION;
      if (settingsRes) {
        setSettings((prev) => ({ ...prev, ...settingsRes }));
      }

      await loadRegionForecast(effectiveRegion);
    } catch (err) {
      console.error('Failed to load application data:', err);
      setError(
        err?.message ||
        'Unable to connect to the backend scheduler service.'
      );
      setCarbonForecast([]);
      setCurrentIntensity(null);
    } finally {
      setLoading(false);
    }
  }, [loadRegionForecast]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // ------------------------------------------------
  // ADD / UPDATE JOBS & REFRESH ANALYTICS
  // ------------------------------------------------

  const refreshAnalytics = useCallback(async () => {
    try {
      const latest = await getAnalytics();
      setAnalytics(latest);
    } catch {
      // Keep previous analytics if refresh fails silently
    }
  }, []);

  const handleAddJob = (newJob) => {
    const normalizedJob = normalizeJob(newJob);

    setJobs((previousJobs) => [
      normalizedJob,
      ...previousJobs.filter(
        (job) => job.id !== normalizedJob.id
      ),
    ]);
    refreshAnalytics();
  };

  const handleUpdateJob = (updatedJob) => {
    const normalizedJob = normalizeJob(updatedJob);

    setJobs((previousJobs) =>
      previousJobs.map((job) =>
        job.id === normalizedJob.id ? normalizedJob : job
      )
    );
    refreshAnalytics();
  };

  // ------------------------------------------------
  // UPDATE SETTINGS (PERSISTED TO BACKEND)
  // ------------------------------------------------

  const handleUpdateSettings = async (newSettings) => {
    const saved = await updateSettings(newSettings);
    setSettings((previousSettings) => ({
      ...previousSettings,
      ...saved,
    }));
    if (saved?.defaultRegion && saved.defaultRegion !== forecastInfo.region) {
      await loadRegionForecast(saved.defaultRegion);
    }
    return saved;
  };

  // ------------------------------------------------
  // LOADING SCREEN
  // ------------------------------------------------

  if (loading) {
    return (
      <div className="app-loading">
        <h2>Loading Carbon-Aware Scheduler...</h2>
        <p>Connecting to the backend and WattTime forecast service...</p>
      </div>
    );
  }

  // ------------------------------------------------
  // APPLICATION ROUTES
  // ------------------------------------------------

  return (
    <Router>
      <div className="app-container">
        <Sidebar />

        <div className="main-wrapper">
          <Header
            currentIntensity={currentIntensity}
            forecastInfo={forecastInfo}
          />

          <main className="main-content">
            {(error || forecastError) && (
              <div
                className="card error-message"
                role="alert"
              >
                <strong>
                  {error ? 'Backend Connection Error' : 'WattTime Forecast Warning'}
                </strong>

                <p>{error || forecastError}</p>

                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={loadData}
                >
                  Retry
                </button>
              </div>
            )}

            <Routes>
              <Route
                path="/"
                element={
                  <Dashboard
                    jobs={jobs}
                    regions={regions}
                    analytics={analytics}
                    carbonForecast={carbonForecast}
                    currentIntensity={currentIntensity}
                    forecastInfo={forecastInfo}
                  />
                }
              />

              <Route
                path="/schedule"
                element={
                  <ScheduleWorkload
                    onAddJob={handleAddJob}
                    carbonForecast={carbonForecast}
                    regions={regions}
                    settings={settings}
                  />
                }
              />

              <Route
                path="/jobs"
                element={<Jobs jobs={jobs} onRefreshJobs={loadData} />}
              />

              <Route
                path="/jobs/:id"
                element={<JobDetails jobs={jobs} onUpdateJob={handleUpdateJob} />}
              />

              <Route
                path="/carbon"
                element={
                  <CarbonForecast
                    carbonForecast={carbonForecast}
                    forecastInfo={forecastInfo}
                    regions={regions}
                    forecastError={forecastError}
                    onSelectRegion={loadRegionForecast}
                  />
                }
              />

              <Route
                path="/history"
                element={<History jobs={jobs} />}
              />

              <Route
                path="/settings"
                element={
                  <Settings
                    settings={settings}
                    regions={regions}
                    systemHealth={systemHealth}
                    onUpdateSettings={handleUpdateSettings}
                    onRefreshStatus={loadData}
                  />
                }
              />
            </Routes>
          </main>
        </div>
      </div>
    </Router>
  );
}
