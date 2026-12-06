import React, { useEffect, useState } from 'react';
import {
  Settings as SettingsIcon,
  Save,
  Activity,
  Code,
  CheckCircle,
  AlertCircle,
  RefreshCw,
} from 'lucide-react';

export default function Settings({
  settings = {},
  regions = [],
  systemHealth = null,
  onUpdateSettings,
  onRefreshStatus,
}) {
  const [formData, setFormData] = useState({
    defaultRegion: settings.defaultRegion || 'CAISO_NORTH',
    carbonAware: settings.carbonAware !== undefined ? settings.carbonAware : true,
    allowRegionChange: settings.allowRegionChange !== undefined ? settings.allowRegionChange : true,
    optimizationObjective: settings.optimizationObjective || 'Carbon',
    runtimeSafetyMargin: settings.runtimeSafetyMargin || '10%',
    cpuCores: settings.cpuCores ?? 2,
    memoryGb: settings.memoryGb ?? 2,
  });

  const [isSaving, setIsSaving] = useState(false);
  const [savedSuccess, setSavedSuccess] = useState(false);
  const [saveError, setSaveError] = useState('');

  useEffect(() => {
    setFormData({
      defaultRegion: settings.defaultRegion || 'CAISO_NORTH',
      carbonAware: settings.carbonAware !== undefined ? settings.carbonAware : true,
      allowRegionChange: settings.allowRegionChange !== undefined ? settings.allowRegionChange : true,
      optimizationObjective: settings.optimizationObjective || 'Carbon',
      runtimeSafetyMargin: settings.runtimeSafetyMargin || '10%',
      cpuCores: settings.cpuCores ?? 2,
      memoryGb: settings.memoryGb ?? 2,
    });
  }, [settings]);

  const handleChange = (e) => {
    const { name, value, type, checked } = e.target;
    setFormData((prev) => ({
      ...prev,
      [name]: type === 'checkbox' ? checked : value,
    }));
    setSaveError('');
    setSavedSuccess(false);
  };

  const handleSave = async (e) => {
    e.preventDefault();
    setIsSaving(true);
    setSaveError('');
    setSavedSuccess(false);

    try {
      await onUpdateSettings({
        ...formData,
        cpuCores: Number(formData.cpuCores),
        memoryGb: Number(formData.memoryGb),
      });
      setSavedSuccess(true);
      setTimeout(() => setSavedSuccess(false), 3000);
    } catch (err) {
      setSaveError(err?.message || 'Failed to save configuration to backend.');
    } finally {
      setIsSaving(false);
    }
  };

  const backendOk = Boolean(systemHealth?.success);
  const dbConnected = Boolean(systemHealth?.database?.connected);
  const watttimeConfigured = Boolean(systemHealth?.watttime?.configured);
  const watttimeLiveVerified = systemHealth?.watttime?.liveVerified;
  const watttimeMessage =
    systemHealth?.watttime?.liveMessage ||
    systemHealth?.watttime?.message ||
    'Status unavailable';

  return (
    <div className="page-container">
      <div className="page-header-block">
        <h1 className="page-title">System Settings & Configuration</h1>
        <p className="page-description">
          Configure persistent scheduling defaults, resource assumptions, and inspect live backend & WattTime status.
        </p>
      </div>

      <div className="settings-layout">
        {/* Main Settings Card */}
        <div className="card settings-card">
          <div className="card-header">
            <div className="card-title-group">
              <SettingsIcon size={20} className="text-green-accent" />
              <h2 className="card-title">Persistent Scheduler Preferences</h2>
            </div>
          </div>
          <div className="card-body">
            <form onSubmit={handleSave} className="form-grid">
              {/* Default Region */}
              <div className="form-group full-width">
                <label className="form-label">Default Grid / Cloud Region</label>
                <select
                  name="defaultRegion"
                  value={formData.defaultRegion}
                  onChange={handleChange}
                  className="form-select"
                  disabled={regions.length === 0}
                >
                  {regions.length === 0 ? (
                    <option value={formData.defaultRegion}>
                      {formData.defaultRegion} (Region list unavailable)
                    </option>
                  ) : (
                    regions.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name} — {r.cloud_region}
                      </option>
                    ))
                  )}
                </select>
              </div>

              {/* Default Optimization Objective */}
              <div className="form-group">
                <label className="form-label">Default Optimization Objective</label>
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

              {/* Safety Margin */}
              <div className="form-group">
                <label className="form-label">Default Runtime Safety Margin</label>
                <select
                  name="runtimeSafetyMargin"
                  value={formData.runtimeSafetyMargin}
                  onChange={handleChange}
                  className="form-select"
                >
                  <option value="0%">0% (Exact estimate)</option>
                  <option value="10%">10% (Recommended)</option>
                  <option value="20%">20% (Conservative)</option>
                </select>
              </div>

              {/* Default Resource Assumptions */}
              <div className="form-group">
                <label className="form-label">Default vCPU Cores</label>
                <input
                  type="number"
                  name="cpuCores"
                  min="0.5"
                  max="64"
                  step="0.5"
                  value={formData.cpuCores}
                  onChange={handleChange}
                  className="form-input"
                />
              </div>

              <div className="form-group">
                <label className="form-label">Default Memory (GB)</label>
                <input
                  type="number"
                  name="memoryGb"
                  min="0.5"
                  max="128"
                  step="0.5"
                  value={formData.memoryGb}
                  onChange={handleChange}
                  className="form-input"
                />
              </div>

              {/* Toggles */}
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
                    <strong>Enable Carbon-Aware Scheduling by Default:</strong> Optimize execution windows instead of running immediately.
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
                    <strong>Enable Multi-Region Optimization by Default:</strong> Evaluate all accessible regions from the backend registry.
                  </span>
                </label>
              </div>

              {saveError && (
                <div className="field-error-text full-width" role="alert">
                  <AlertCircle size={15} style={{ display: 'inline', marginRight: 6 }} />
                  {saveError}
                </div>
              )}

              {/* Save button */}
              <div className="form-actions full-width flex-between-center">
                <button type="submit" className="btn btn-primary" disabled={isSaving}>
                  <Save size={18} />
                  <span>{isSaving ? 'Saving...' : 'Save Configuration'}</span>
                </button>

                {savedSuccess && (
                  <span className="text-green-accent flex-center gap-xs font-medium">
                    <CheckCircle size={16} /> Saved to SQLite backend!
                  </span>
                )}
              </div>
            </form>
          </div>
        </div>

        {/* API Health & Integration Info Card */}
        <div className="card integration-info-card">
          <div className="card-header">
            <div className="card-title-group">
              <Activity size={20} className="text-green-accent" />
              <h2 className="card-title">Verified Grid & Backend Status</h2>
            </div>
          </div>
          <div className="card-body">
            <div className="status-item-box">
              <span className="status-item-label">Scheduler Backend & SQLite</span>
              <span
                className={`status-item-value font-medium flex-center gap-xs ${
                  backendOk && dbConnected ? 'text-green-accent' : 'text-danger'
                }`}
              >
                <span className={`badge-dot ${backendOk && dbConnected ? 'dot-green' : 'dot-red'}`} />
                {backendOk && dbConnected
                  ? 'Connected (Flask API + SQLite)'
                  : 'Disconnected or Database Error'}
              </span>
            </div>

            <div className="status-item-box">
              <span className="status-item-label">WattTime API v3 Verification</span>
              <span
                className={`status-item-value font-medium flex-center gap-xs ${
                  watttimeLiveVerified === true
                    ? 'text-green-accent'
                    : watttimeLiveVerified === false || !watttimeConfigured
                      ? 'text-danger'
                      : 'text-muted'
                }`}
              >
                <span
                  className={`badge-dot ${
                    watttimeLiveVerified === true ? 'dot-green' : 'dot-red'
                  }`}
                />
                {watttimeMessage}
              </span>
            </div>

            <div className="status-item-box">
              <span className="status-item-label">Configured Regions</span>
              <span className="status-item-value text-muted font-mono">
                {regions.length > 0
                  ? `${regions.length} active (${regions.map((r) => r.id).join(', ')})`
                  : 'Unavailable'}
              </span>
            </div>

            <div className="backend-integration-note">
              <h4><Code size={16} /> Component Power & Pricing Model</h4>
              <p>
                Energy estimates derive from CPU cores, memory GB, and documented platform overhead
                (default 2 vCPU, 2 GB RAM = 60.76 W). Serverless cost estimates follow AWS Lambda x86
                reference pricing without synthetic carbon discounts.
              </p>
            </div>

            <div className="margin-top-lg">
              <button
                type="button"
                className="btn btn-outline btn-sm full-width"
                onClick={onRefreshStatus}
              >
                <RefreshCw size={15} style={{ marginRight: 6 }} />
                Refresh Backend & WattTime Status
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
