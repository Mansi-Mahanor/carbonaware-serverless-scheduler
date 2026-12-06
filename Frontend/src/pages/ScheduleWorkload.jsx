import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { scheduleLiveJob } from '../utils/api';

import {
  CalendarPlus,
  CheckCircle,
  Leaf,
  Clock,
  Globe,
  Zap,
  AlertCircle,
  ArrowRight,
  UploadCloud,
  FileText,
  DollarSign,
} from 'lucide-react';

const JOB_TYPES = [
  'CSV Processing',
  'Data Analysis',
  'Data Processing',
  'Machine Learning',
  'Report Generation',
  'Database Backup',
];

const PRIORITY_OPTIONS = [
  'Low',
  'Normal',
  'High',
  'Critical',
];

export default function ScheduleWorkload({
  onAddJob,
  carbonForecast = [],
  regions = [],
  settings = {},
}) {
  const navigate = useNavigate();

  const [formData, setFormData] = useState({
    name: '',
    type: 'CSV Processing',
    estimatedRuntime: '30',
    deadline: '23:00',
    priority: 'Normal',
    preferredRegion: settings.defaultRegion || 'CAISO_NORTH',
    allowRegionChange: settings.allowRegionChange !== undefined ? Boolean(settings.allowRegionChange) : false,
    carbonAware: settings.carbonAware !== undefined ? Boolean(settings.carbonAware) : true,
    optimizationObjective: settings.optimizationObjective || 'Carbon',
    cpuCores: String(settings.cpuCores ?? 2),
    memoryGb: String(settings.memoryGb ?? 2),
    dataSizeGb: '0',
  });

  useEffect(() => {
    setFormData((prev) => ({
      ...prev,
      preferredRegion: settings.defaultRegion || prev.preferredRegion,
      allowRegionChange:
        settings.allowRegionChange !== undefined
          ? Boolean(settings.allowRegionChange)
          : prev.allowRegionChange,
      carbonAware:
        settings.carbonAware !== undefined
          ? Boolean(settings.carbonAware)
          : prev.carbonAware,
      optimizationObjective: settings.optimizationObjective || prev.optimizationObjective,
      cpuCores: settings.cpuCores != null ? String(settings.cpuCores) : prev.cpuCores,
      memoryGb: settings.memoryGb != null ? String(settings.memoryGb) : prev.memoryGb,
    }));
  }, [settings]);

  const [attachedFile, setAttachedFile] = useState(null);
  const [errors, setErrors] = useState({});
  const [schedulingResult, setSchedulingResult] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const handleChange = (event) => {
    const { name, value, type, checked } = event.target;

    setFormData((previous) => ({
      ...previous,
      [name]: type === 'checkbox' ? checked : value,
    }));

    if (errors[name]) {
      setErrors((previous) => ({
        ...previous,
        [name]: '',
      }));
    }
  };

  const validate = () => {
    const newErrors = {};
    const runtime = Number(formData.estimatedRuntime);
    const cpu = Number(formData.cpuCores);
    const mem = Number(formData.memoryGb);

    if (!formData.name.trim()) {
      newErrors.name = 'Job name is required.';
    }

    if (!Number.isFinite(runtime) || runtime <= 0 || runtime > 1440) {
      newErrors.estimatedRuntime = 'Enter a runtime between 1 and 1440 minutes.';
    }

    if (!formData.deadline) {
      newErrors.deadline = 'Deadline time is required.';
    }

    if (!Number.isFinite(cpu) || cpu <= 0 || cpu > 64) {
      newErrors.cpuCores = 'vCPU cores must be between 0.5 and 64.';
    }

    if (!Number.isFinite(mem) || mem <= 0 || mem > 128) {
      newErrors.memoryGb = 'Memory GB must be between 0.5 and 128.';
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = async (event) => {
    event.preventDefault();

    if (!validate()) return;

    setIsSubmitting(true);
    setSchedulingResult(null);
    setErrors({});

    try {
      const [hours, minutes] = formData.deadline.split(':').map(Number);
      const now = new Date();
      const localDeadline = new Date(
        now.getFullYear(),
        now.getMonth(),
        now.getDate(),
        hours,
        minutes,
        0,
        0
      );

      if (localDeadline <= now) {
        localDeadline.setDate(localDeadline.getDate() + 1);
      }

      const requestBody = {
        name: formData.name.trim(),
        type: formData.type,
        estimatedRuntime: Number(formData.estimatedRuntime),
        deadlineUtc: localDeadline.toISOString(),
        region: formData.preferredRegion,
        preferredRegion: formData.preferredRegion,
        allowRegionChange: Boolean(formData.allowRegionChange),
        carbonAware: Boolean(formData.carbonAware),
        priority: formData.priority,
        optimizationObjective: formData.optimizationObjective,
        cpuCores: Number(formData.cpuCores),
        memoryGb: Number(formData.memoryGb),
        dataSizeGb: Number(formData.dataSizeGb) || 0,
        horizonHours: 24,
      };

      const result = await scheduleLiveJob(requestBody, attachedFile);

      if (result.status !== 'Scheduled') {
        throw new Error(
          result.reason ||
            result.message ||
            'No feasible execution window was found. Check the forecast coverage and deadline.'
        );
      }

      if (result.savedJob && onAddJob) {
        onAddJob(result.savedJob);
      }

      setSchedulingResult({
        selectedTime: result.selectedTimeUtc || result.selectedTime || 'Not provided',
        selectedRegion: result.region || formData.preferredRegion,
        cloudRegion: result.cloudRegion || null,
        carbonIntensity:
          result.averageCarbonIntensityGramsPerKWh != null
            ? Number(result.averageCarbonIntensityGramsPerKWh)
            : null,
        estimatedEnergy: result.estimatedEnergyKWh ?? null,
        estimatedCO2: result.estimatedCO2Grams ?? null,
        co2Saved: result.co2SavedGramsVsEarliest ?? null,
        co2ReductionPercent: result.co2ReductionPercent ?? null,
        costUsd: result.costUsd ?? null,
        delayMinutes: result.delayMinutes ?? null,
        optimizationObjective: result.optimizationObjective || formData.optimizationObjective,
        optimizationMetadata: result.optimizationMetadata || null,
        coverageStatus: result.coverageStatus || 'complete',
        warnings: Array.isArray(result.warnings) ? result.warnings : [],
        powerWatts: result.powerWatts ?? null,
        estimatedRuntime: result.estimatedRuntime ?? Number(formData.estimatedRuntime),
        deadline: result.deadlineUtc || localDeadline.toISOString(),
        status: result.status,
        jobId: result.jobId || result.savedJob?.job_id,
        jobName: formData.name,
        fileName: result.savedJob?.file_name || (attachedFile ? attachedFile.name : null),
        fileSizeBytes: result.savedJob?.file_size_bytes || (attachedFile ? attachedFile.size : null),
      });
    } catch (error) {
      console.error('Live scheduling failed:', error);
      setErrors({
        submit: error.message || 'Failed to schedule the workload.',
      });
    } finally {
      setIsSubmitting(false);
    }
  };

  const formatDateTime = (value) => {
    if (!value || value === 'Not provided') return value || 'Not provided';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString();
  };

  return (
    <div className="page-container">
      <div className="page-header-block">
        <h1 className="page-title">Schedule New Cloud Workload</h1>
        <p className="page-description">
          Submit workload parameters. The scheduler evaluates live regional WattTime forecasts across
          runtime, deadline, emissions, cost, and deferral constraints.
        </p>
      </div>

      <div className="schedule-layout">
        <div className="card schedule-form-card">
          <div className="card-header">
            <div className="card-title-group">
              <CalendarPlus size={20} className="text-green-accent" />
              <h2 className="card-title">Workload Specifications</h2>
            </div>
          </div>

          <div className="card-body">
            <form onSubmit={handleSubmit} className="form-grid">
              <div className="form-group full-width">
                <label className="form-label required">Job Name</label>
                <input
                  type="text"
                  name="name"
                  value={formData.name}
                  onChange={handleChange}
                  placeholder="e.g. Daily Data Analytics Pipeline"
                  className={`form-input ${errors.name ? 'input-error' : ''}`}
                />
                {errors.name && <span className="field-error-text">{errors.name}</span>}
              </div>

              <div className="form-group">
                <label className="form-label">Job Type</label>
                <select name="type" value={formData.type} onChange={handleChange} className="form-select">
                  {JOB_TYPES.map((type) => (
                    <option key={type} value={type}>{type}</option>
                  ))}
                </select>
              </div>

              <div className="form-group">
                <label className="form-label">Priority</label>
                <select name="priority" value={formData.priority} onChange={handleChange} className="form-select">
                  {PRIORITY_OPTIONS.map((priority) => (
                    <option key={priority} value={priority}>{priority}</option>
                  ))}
                </select>
              </div>

              <div className="form-group">
                <label className="form-label">Optimization Objective</label>
                <select
                  name="optimizationObjective"
                  value={formData.optimizationObjective}
                  onChange={handleChange}
                  className="form-select"
                >
                  <option value="Carbon">Carbon (70% carbon, 15% cost, 15% delay)</option>
                  <option value="Cost">Cost (15% carbon, 70% cost, 15% delay)</option>
                  <option value="Balanced">Balanced (40% carbon, 40% cost, 20% delay)</option>
                </select>
              </div>

              <div className="form-group">
                <label className="form-label required">Estimated Runtime (minutes)</label>
                <div className="input-group">
                  <input
                    type="number"
                    name="estimatedRuntime"
                    value={formData.estimatedRuntime}
                    onChange={handleChange}
                    min="1"
                    max="1440"
                    className={`form-input ${errors.estimatedRuntime ? 'input-error' : ''}`}
                  />
                  <span className="input-addon">min</span>
                </div>
                {errors.estimatedRuntime && (
                  <span className="field-error-text">{errors.estimatedRuntime}</span>
                )}
              </div>

              <div className="form-group">
                <label className="form-label required">Deadline (Local HH:MM)</label>
                <input
                  type="time"
                  name="deadline"
                  value={formData.deadline}
                  onChange={handleChange}
                  className={`form-input ${errors.deadline ? 'input-error' : ''}`}
                />
                {errors.deadline && <span className="field-error-text">{errors.deadline}</span>}
              </div>

              <div className="form-group">
                <label className="form-label">Preferred Grid / Cloud Region</label>
                <select
                  name="preferredRegion"
                  value={formData.preferredRegion}
                  onChange={handleChange}
                  className="form-select"
                >
                  {regions.length > 0 ? (
                    regions.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name} ({r.cloud_region})
                      </option>
                    ))
                  ) : (
                    <option value={formData.preferredRegion}>{formData.preferredRegion}</option>
                  )}
                </select>
              </div>

              <div className="form-group">
                <label className="form-label">vCPU Cores</label>
                <input
                  type="number"
                  name="cpuCores"
                  min="0.5"
                  max="64"
                  step="0.5"
                  value={formData.cpuCores}
                  onChange={handleChange}
                  className={`form-input ${errors.cpuCores ? 'input-error' : ''}`}
                />
                {errors.cpuCores && <span className="field-error-text">{errors.cpuCores}</span>}
              </div>

              <div className="form-group">
                <label className="form-label">Memory (GB)</label>
                <input
                  type="number"
                  name="memoryGb"
                  min="0.5"
                  max="128"
                  step="0.5"
                  value={formData.memoryGb}
                  onChange={handleChange}
                  className={`form-input ${errors.memoryGb ? 'input-error' : ''}`}
                />
                {errors.memoryGb && <span className="field-error-text">{errors.memoryGb}</span>}
              </div>

              {formData.allowRegionChange && (
                <div className="form-group full-width">
                  <label className="form-label">Cross-Region Data Transfer Size (GB)</label>
                  <input
                    type="number"
                    name="dataSizeGb"
                    min="0"
                    max="10000"
                    step="0.1"
                    value={formData.dataSizeGb}
                    onChange={handleChange}
                    className="form-input"
                  />
                  <small>
                    Included in regional cost evaluation when placing outside the preferred region.
                  </small>
                </div>
              )}

              {/* Workload File Upload */}
              <div className="form-group full-width">
                <label className="form-label">Workload File / Script (Optional)</label>
                {!attachedFile ? (
                  <div
                    style={{
                      border: '2px dashed #cbd5e1',
                      borderRadius: 8,
                      padding: '16px 20px',
                      textAlign: 'center',
                      background: 'rgba(241, 245, 249, 0.5)',
                      cursor: 'pointer',
                    }}
                    onClick={() => document.getElementById('workload-file-input').click()}
                  >
                    <input
                      id="workload-file-input"
                      type="file"
                      style={{ display: 'none' }}
                      onChange={(e) => {
                        if (e.target.files && e.target.files[0]) {
                          setAttachedFile(e.target.files[0]);
                        }
                      }}
                    />
                    <UploadCloud size={24} style={{ color: '#10b981', marginBottom: 6 }} />
                    <div style={{ fontSize: 13, fontWeight: 500 }}>
                      Click to attach a workload file or script package
                    </div>
                    <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
                      Supports Python scripts (.py), data files (.csv, .json), bash (.sh), or archives (max 15MB)
                    </div>
                  </div>
                ) : (
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '10px 14px',
                      borderRadius: 6,
                      background: '#f8fafc',
                      border: '1px solid #e2e8f0',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <FileText size={20} className="text-green-accent" />
                      <div>
                        <div style={{ fontSize: 13, fontWeight: 600 }}>{attachedFile.name}</div>
                        <div style={{ fontSize: 12, color: '#64748b' }}>
                          Client size: {(attachedFile.size / 1024).toFixed(1)} KB
                          {attachedFile.type ? ` · ${attachedFile.type}` : ''}
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ color: '#dc2626' }}
                      onClick={() => setAttachedFile(null)}
                    >
                      Remove
                    </button>
                  </div>
                )}
              </div>

              <div className="form-group full-width checkbox-group-box">
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    name="carbonAware"
                    checked={formData.carbonAware}
                    onChange={handleChange}
                  />
                  <span className="checkbox-custom" />
                  <span className="checkbox-text">
                    <strong>Carbon-Aware / Multi-Objective Optimization</strong>: Evaluate feasible
                    windows using the selected objective instead of immediate execution.
                  </span>
                </label>

                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    name="allowRegionChange"
                    checked={formData.allowRegionChange}
                    onChange={handleChange}
                  />
                  <span className="checkbox-custom" />
                  <span className="checkbox-text">
                    <strong>Enable Multi-Region Optimization</strong>: Compare live forecasts across
                    all accessible supported regions (partial failures fall back safely with warnings).
                  </span>
                </label>
              </div>

              {errors.submit && (
                <div className="field-error-text full-width" role="alert">
                  <AlertCircle size={16} style={{ display: 'inline', marginRight: 6 }} />
                  {errors.submit}
                </div>
              )}

              <div className="form-actions full-width">
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="btn btn-primary btn-lg full-width"
                >
                  {isSubmitting ? 'Optimizing Live Schedule...' : 'Submit Workload'}
                </button>
              </div>
            </form>
          </div>
        </div>

        <div className="schedule-result-sidebar">
          {schedulingResult ? (
            <div className="card result-card animate-fade-in">
              <div className="result-card-header">
                <CheckCircle size={24} className="text-green-accent" />
                <div>
                  <h3 className="result-title">Scheduling Result</h3>
                  <span className="result-job-id">{schedulingResult.jobId || 'Job saved'}</span>
                </div>
              </div>

              <div className="result-body">
                <div className="result-item highlight-item">
                  <span className="result-label">
                    <Clock size={16} />
                    Selected Execution Window
                  </span>
                  <span className="result-value text-green-accent">
                    {formatDateTime(schedulingResult.selectedTime)}
                  </span>
                </div>

                <div className="result-item">
                  <span className="result-label">
                    <Globe size={16} />
                    Selected Region
                  </span>
                  <span className="result-value">
                    {schedulingResult.selectedRegion}
                    {schedulingResult.cloudRegion ? ` (${schedulingResult.cloudRegion})` : ''}
                  </span>
                </div>

                <div className="result-item">
                  <span className="result-label">Optimization Objective</span>
                  <span className="result-value">{schedulingResult.optimizationObjective}</span>
                </div>

                <div className="result-item">
                  <span className="result-label">
                    <Leaf size={16} />
                    Predicted Carbon Intensity
                  </span>
                  <span className="result-value">
                    {Number.isFinite(schedulingResult.carbonIntensity)
                      ? `${schedulingResult.carbonIntensity.toFixed(2)} gCO₂/kWh`
                      : 'Not provided'}
                  </span>
                </div>

                <div className="result-item">
                  <span className="result-label">
                    <Zap size={16} />
                    Estimated CO₂ (Model)
                  </span>
                  <span className="result-value">
                    {schedulingResult.estimatedCO2 != null
                      ? `${schedulingResult.estimatedCO2} g CO₂`
                      : 'Unavailable'}
                  </span>
                </div>

                <div className="result-item">
                  <span className="result-label">
                    <DollarSign size={16} />
                    Estimated Cost (AWS Ref.)
                  </span>
                  <span className="result-value">
                    {schedulingResult.costUsd != null
                      ? `$${Number(schedulingResult.costUsd).toFixed(5)} USD`
                      : 'Unavailable'}
                  </span>
                </div>

                <div className="result-item">
                  <span className="result-label">Expected Deferral</span>
                  <span className="result-value">
                    {schedulingResult.delayMinutes != null
                      ? `${schedulingResult.delayMinutes} min`
                      : 'N/A'}
                  </span>
                </div>

                {schedulingResult.co2Saved != null && (
                  <div className="result-item">
                    <span className="result-label">Baseline CO₂ Delta</span>
                    <span className="result-value">
                      {Number(schedulingResult.co2Saved).toFixed(2)} g
                      {schedulingResult.co2ReductionPercent != null
                        ? ` (${Number(schedulingResult.co2ReductionPercent).toFixed(1)}%)`
                        : ''}
                    </span>
                  </div>
                )}

                {schedulingResult.optimizationMetadata?.explanation && (
                  <div className="placeholder-info-box" style={{ marginTop: 8 }}>
                    <AlertCircle size={15} />
                    <span>{schedulingResult.optimizationMetadata.explanation}</span>
                  </div>
                )}

                {schedulingResult.warnings?.length > 0 && (
                  <div
                    className="placeholder-info-box"
                    style={{ marginTop: 8, background: '#fffbeb', borderColor: '#fcd34d', color: '#92400e' }}
                  >
                    <AlertCircle size={15} />
                    <span>
                      Partial regional coverage ({schedulingResult.coverageStatus}):{' '}
                      {schedulingResult.warnings.join(' | ')}
                    </span>
                  </div>
                )}

                <div className="result-item">
                  <span className="result-label">Scheduling Status</span>
                  <span className="result-status-badge badge-scheduled">
                    {schedulingResult.status}
                  </span>
                </div>
              </div>

              <div className="result-footer">
                <button
                  type="button"
                  className="btn btn-outline full-width"
                  onClick={() => {
                    if (schedulingResult.jobId) {
                      navigate(`/jobs/${schedulingResult.jobId}`);
                    } else {
                      navigate('/jobs');
                    }
                  }}
                >
                  <span>View Job Details</span>
                  <ArrowRight size={16} />
                </button>
              </div>
            </div>
          ) : (
            <div className="card result-placeholder-card">
              <Leaf size={48} className="placeholder-icon" />
              <h3>Scheduling Analysis</h3>
              <p>
                Configure your workload, optimization objective, and region preference to compute a
                feasible execution window from live WattTime forecasts.
              </p>
              <div className="placeholder-info-box">
                <AlertCircle size={16} />
                <span>
                  Hard runtime and deadline constraints are enforced before optimizing across carbon,
                  cost, and scheduling delay.
                </span>
              </div>
              <p>Active region forecast points: {carbonForecast.length}</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
