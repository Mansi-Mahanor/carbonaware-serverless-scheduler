import React, { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import StatusBadge from '../components/StatusBadge';
import { getJob, executeJob, cancelJob } from '../utils/api';

import {
  ArrowLeft,
  Clock,
  Globe,
  Leaf,
  Zap,
  Calendar,
  CheckCircle2,
  AlertTriangle,
  Play,
  FileText,
  Info,
  XCircle,
  DollarSign,
  TrendingDown,
  Cpu,
} from 'lucide-react';

export default function JobDetails({ jobs = [], onUpdateJob = null }) {

  const { id } = useParams();
  const navigate = useNavigate();

  const [job, setJob] = useState(
    jobs.find((j) => j.id === id) || null
  );

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [isExecuting, setIsExecuting] = useState(false);
  const [executionMessage, setExecutionMessage] = useState('');

  const handleSimulateExecution = async () => {
    if (!job?.id) return;
    try {
      setIsExecuting(true);
      setExecutionMessage('');
      const res = await executeJob(job.id);
      if (res && res.success && res.job) {
        setJob(res.job);
        if (onUpdateJob) {
          onUpdateJob(res.job);
        }
        setExecutionMessage('Workload executed successfully (demonstration simulation).');
      } else {
        throw new Error(res?.message || 'Execution simulation failed.');
      }
    } catch (err) {
      console.error('Execution simulation error:', err);
      setExecutionMessage(err.message || 'Execution failed.');
    } finally {
      setIsExecuting(false);
    }
  };

  const handleCancelJob = async () => {
    if (!job?.id) return;
    try {
      setIsExecuting(true);
      const res = await cancelJob(job.id);
      if (res) {
        setJob(res);
        if (onUpdateJob) onUpdateJob(res);
        setExecutionMessage('Workload has been cancelled.');
      }
    } catch (err) {
      setExecutionMessage(err.message || 'Failed to cancel workload.');
    } finally {
      setIsExecuting(false);
    }
  };

  // ==========================================
  // FETCH JOB FROM BACKEND
  // ==========================================

  useEffect(() => {

    async function loadJob() {

      try {

        setLoading(true);
        setError('');

        const backendJob = await getJob(id);

        setJob(backendJob);

      } catch (err) {

        console.error('Failed to load job:', err);

        // If backend fails, try existing App state
        const localJob = jobs.find((j) => j.id === id);

        if (localJob) {
          setJob(localJob);
        } else {
          setError('Job not found.');
        }

      } finally {

        setLoading(false);

      }

    }

    if (id) {
      loadJob();
    }

  }, [id, jobs]);


  // ==========================================
  // LOADING
  // ==========================================

  if (loading && !job) {

    return (
      <div className="page-container">

        <div className="card text-center padding-xl">

          <h2>Loading Job Details...</h2>

          <p>
            Fetching job information from the scheduler backend.
          </p>

        </div>

      </div>
    );

  }


  // ==========================================
  // JOB NOT FOUND
  // ==========================================

  if (!job) {

    return (
      <div className="page-container">

        <div className="card text-center padding-xl">

          <AlertTriangle
            size={48}
            className="text-amber margin-auto"
          />

          <h2>Job Not Found</h2>

          <p>
            {error || `No workload job matches ID ${id}.`}
          </p>

          <button
            className="btn btn-primary margin-top-md"
            onClick={() => navigate('/jobs')}
          >
            Back to Jobs
          </button>

        </div>

      </div>
    );

  }


  // ==========================================
  // TIMELINE
  // ==========================================

  const timelineSteps = [

    {
      key: 'submitted',
      title: 'Submitted',
      desc: `Job registered at ${job.createdAt}`
    },

    {
      key: 'analysis',
      title: 'Carbon Analysis',
      desc: 'Evaluated grid intensity forecast across slots & regions'
    },

    {
      key: 'selected',
      title: 'Best Slot Selected',
      desc: `Slot ${job.selectedTime} (${job.carbonIntensity} gCO₂eq/kWh)`
    },

    {
      key: 'waiting',
      title: 'Waiting',
      desc: 'Queued for optimal low-carbon execution window'
    },

    {
      key: 'executed',
      title: 'Workload Executed',
      desc: 'Simulated serverless execution on cloud provider'
    },

    {
      key: 'completed',
      title: 'Completed',
      desc: job.completedAt
        ? `Finished at ${job.completedAt}`
        : 'Awaiting completion'
    }

  ];


  // ==========================================
  // ACTIVE TIMELINE STEP
  // ==========================================

  const getActiveStepIndex = (status) => {

    switch (status) {

      case 'Submitted':
      case 'Pending':
        return 1;

      case 'Scheduled':
      case 'Waiting':
        return 3;

      case 'Running':
        return 4;

      case 'Completed':
        return 6;

      case 'Failed':
      case 'Cancelled':
        return 2;

      default:
        return 2;

    }

  };

  const isFutureScheduled = (() => {
    if (!job?.selectedTime) return false;
    const t = new Date(job.selectedTime).getTime();
    return Number.isFinite(t) && t > Date.now();
  })();

  const activeStepIdx = getActiveStepIndex(job.status);


  return (

    <div className="page-container">

      {/* ======================================
          TOP NAVIGATION
      ====================================== */}

      <div className="details-nav-header">

        <button
          className="btn btn-outline btn-sm"
          onClick={() => navigate('/jobs')}
        >

          <ArrowLeft size={16} />

          <span>Back to Jobs</span>

        </button>


        <div className="details-header-status">

          <span className="details-job-id font-mono">
            {job.id}
          </span>

          <StatusBadge status={job.status} />

        </div>

      </div>

      {/* DEMONSTRATION SIMULATION BANNER */}
      <div className="card" style={{ marginBottom: 20, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
        <div className="card-body" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12, padding: '12px 18px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flex: 1, minWidth: 260 }}>
            <Info size={20} className="text-muted" style={{ flexShrink: 0 }} />
            <span style={{ fontSize: 13, color: '#475569' }}>
              <strong>Demonstration Mode:</strong> Local controlled Python execution (not real cloud hardware).
              {isFutureScheduled && ['Scheduled', 'Waiting', 'Pending'].includes(job.status)
                ? ` Waiting for scheduled window (${new Date(job.selectedTime).toLocaleString()}). Execution is blocked until scheduled time is reached.`
                : ' Wall-clock execution runtime is measured separately from the simulated workload window.'}
            </span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            {['Scheduled', 'Pending', 'Waiting'].includes(job.status) && (
              <div style={{ display: 'flex', gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={handleSimulateExecution}
                  disabled={isExecuting || isFutureScheduled}
                  title={isFutureScheduled ? 'Workload cannot execute before its scheduled time' : 'Execute due workload now'}
                  style={{ display: 'flex', alignItems: 'center', gap: 6 }}
                >
                  <Play size={15} />
                  <span>
                    {isExecuting
                      ? 'Executing...'
                      : isFutureScheduled
                        ? 'Waiting for Scheduled Time'
                        : 'Run Controlled Workload'}
                  </span>
                </button>
                <button
                  type="button"
                  className="btn btn-outline btn-sm text-danger"
                  onClick={handleCancelJob}
                  disabled={isExecuting}
                  style={{ display: 'flex', alignItems: 'center', gap: 6 }}
                >
                  <XCircle size={15} />
                  <span>Cancel</span>
                </button>
              </div>
            )}

            {job.status === 'Completed' && (
              <span className="badge-carbon status-low" style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <CheckCircle2 size={13} /> Completed (Demonstration)
              </span>
            )}
          </div>
        </div>
        {executionMessage && (
          <div style={{ padding: '0 18px 12px', fontSize: 13, color: executionMessage.toLowerCase().includes('fail') || executionMessage.toLowerCase().includes('cannot') ? '#dc2626' : '#10b981' }}>
            {executionMessage}
          </div>
        )}
      </div>


      {/* ======================================
          MAIN DETAILS
      ====================================== */}

      <div className="job-details-grid">


        {/* ====================================
            JOB INFORMATION
        ==================================== */}

        <div className="card job-info-card">

          <div className="card-header">

            <div>

              <span className="job-type-badge">
                {job.type}
              </span>

              <h1 className="job-title-main">
                {job.name}
              </h1>

            </div>

          </div>


          <div className="card-body">

            <div className="details-props-grid">


              <div className="prop-item">

                <span className="prop-label">
                  <Clock size={16} />
                  Estimated Workload Runtime
                </span>

                <span className="prop-value">
                  {job.estimatedRuntime} minutes (planned)
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <Clock size={16} />
                  Actual Script Wall-Clock Runtime (Demo)
                </span>

                <span className="prop-value">

                  {job.actualRuntime != null
                    ? (job.actualRuntimeSeconds != null
                        ? `${job.actualRuntimeSeconds}s (${Number(job.actualRuntime).toFixed(4)} min)`
                        : `${job.actualRuntime} minutes`)
                    : 'N/A (Pending scheduled window)'}

                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <Calendar size={16} />
                  Deadline
                </span>

                <span className="prop-value">
                  {job.deadline}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <Clock size={16} />
                  Scheduled Time
                </span>

                <span className="prop-value text-green-accent font-medium">
                  {job.selectedTime || 'Pending'}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <Globe size={16} />
                  Grid Balancing Authority
                </span>

                <span className="prop-value">
                  {job.region || 'CAISO_NORTH'}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <Leaf size={16} />
                  Carbon Intensity
                </span>

                <span className="prop-value">
                  {job.carbonIntensity != null && Number.isFinite(Number(job.carbonIntensity))
                    ? `${Number(job.carbonIntensity).toFixed(2)} gCO₂/kWh`
                    : 'N/A'}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <Zap size={16} />
                  Estimated Energy (Model)
                </span>

                <span className="prop-value">
                  {job.estimatedEnergy != null ? `${job.estimatedEnergy} kWh (est.)` : 'Unavailable'}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <Leaf size={16} />
                  Estimated CO₂ (Model)
                </span>

                <span className="prop-value text-green-accent font-medium">

                  {job.estimatedCO2 != null ? `${job.estimatedCO2} gCO₂ (est.)` : 'Unavailable'}

                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  <FileText size={16} />
                  Workload File
                </span>

                <span className="prop-value">
                  {job.fileName || job.file_name ? (
                    <>
                      <strong>{job.fileName || job.file_name}</strong>
                      <span className="text-muted" style={{ fontSize: 12, display: 'block' }}>
                        {(job.fileSizeBytes ?? job.file_size_bytes) != null
                          ? `${Number(job.fileSizeBytes ?? job.file_size_bytes).toLocaleString()} bytes (${((job.fileSizeBytes ?? job.file_size_bytes) / 1024).toFixed(1)} KB)`
                          : ''}
                        {(job.fileType || job.file_type) ? ` · ${job.fileType || job.file_type}` : ''}
                      </span>
                    </>
                  ) : (
                    <span className="text-muted">No file attached</span>
                  )}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  Priority Level
                </span>

                <span className="prop-value">
                  {job.priority || 'Normal'}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  Created At
                </span>

                <span className="prop-value">
                  {job.createdAt}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  Completed At
                </span>

                <span className="prop-value">
                  {job.completedAt || 'In progress / Pending'}
                </span>

              </div>


              <div className="prop-item">

                <span className="prop-label">
                  CO₂ Delta vs. Baseline
                </span>

                <span className="prop-value text-green-accent font-bold">

                  {job.baselineCo2 == null && job.baselineCarbonIntensity == null
                    ? 'Unavailable'
                    : job.baselineCo2 != null && Number(job.baselineCo2) === 0 && Number(job.co2Saved ?? 0) === 0
                      ? '0.00 gCO₂'
                      : job.co2Saved != null
                        ? `${Number(job.co2Saved).toFixed(3)} gCO₂`
                        : 'Unavailable'}

                </span>

              </div>


            </div>

          </div>

        </div>



        {/* ====================================
            BASELINE COMPARISON (MODULE 9 & 10)
        ==================================== */}
        <div className="card" style={{ gridColumn: '1 / -1', marginBottom: 20 }}>
          <div className="card-header">
            <div className="card-title-group">
              <TrendingDown size={20} className="text-green-accent" />
              <h2 className="card-title">Scientific Baseline Comparison</h2>
            </div>
            <span className="card-subtitle-badge">
              Optimization Objective: <strong>{job.optimizationObjective || 'Carbon Priority'}</strong>
            </span>
          </div>
          <div className="card-body">
            <div className="details-props-grid">
              <div className="prop-item">
                <span className="prop-label"><Leaf size={16} /> Baseline CO₂ (Earliest Slot)</span>
                <span className="prop-value">
                  {job.baselineCo2 != null ? `${Number(job.baselineCo2).toFixed(2)} gCO₂` : 'Unavailable'}
                </span>
              </div>
              <div className="prop-item">
                <span className="prop-label"><Leaf size={16} /> Scheduled CO₂ (Model Est.)</span>
                <span className="prop-value text-green-accent font-bold">
                  {job.estimatedCO2 != null ? `${Number(job.estimatedCO2).toFixed(3)} gCO₂` : 'Unavailable'}
                </span>
              </div>
              <div className="prop-item">
                <span className="prop-label"><TrendingDown size={16} /> CO₂ Reduction</span>
                <span className="prop-value text-green-accent font-bold">
                  {job.baselineCo2 == null && job.baselineCarbonIntensity == null
                    ? 'Unavailable'
                    : job.co2ReductionPercent != null
                      ? `${Number(job.co2ReductionPercent).toFixed(1)}%`
                      : job.baselineCo2 != null && Number(job.baselineCo2) === 0 && Number(job.estimatedCO2 ?? 0) === 0
                        ? '0.0%'
                        : 'Undefined (0 baseline)'}
                </span>
              </div>
              <div className="prop-item">
                <span className="prop-label"><Clock size={16} /> Scheduling Deferral</span>
                <span className="prop-value">
                  {job.delayMinutes != null ? `${job.delayMinutes} min` : 'Unavailable'}
                </span>
              </div>
              <div className="prop-item">
                <span className="prop-label"><DollarSign size={16} /> Estimated Serverless Cost</span>
                <span className="prop-value">
                  {job.costUsd != null ? `$${Number(job.costUsd).toFixed(5)} USD` : 'Unavailable'}
                </span>
              </div>
              <div className="prop-item">
                <span className="prop-label"><DollarSign size={16} /> Cost Delta vs. Baseline</span>
                <span className="prop-value">
                  {job.baselineCostUsd != null && job.costUsd != null
                    ? `$${(Number(job.baselineCostUsd) - Number(job.costUsd)).toFixed(5)} USD`
                    : 'Unavailable'}
                </span>
              </div>
            </div>

            {job.optimizationMetadata?.explanation && (
              <div style={{ marginTop: 12, fontSize: 13, color: '#475569' }}>
                <strong>Optimization Decision:</strong> {job.optimizationMetadata.explanation}
              </div>
            )}
            {job.powerAssumptions && (
              <div style={{ marginTop: 6, fontSize: 12, color: '#64748b' }}>
                Power Model: {job.powerAssumptions.power_watts} W ({job.powerAssumptions.power_model},{' '}
                {job.powerAssumptions.cpu_cores} vCPU, {job.powerAssumptions.memory_gb} GB RAM) ·
                Hardware energy measurement: Not implemented (model estimate only).
              </div>
            )}
            {job.regionalMetadata?.warnings?.length > 0 && (
              <div style={{ marginTop: 6, fontSize: 12, color: '#b45309' }}>
                Regional Coverage ({job.regionalMetadata.coverageStatus}):{' '}
                {job.regionalMetadata.warnings.join(' | ')}
              </div>
            )}
          </div>
        </div>

        {/* ====================================
            CONTROLLED WORKLOAD EXECUTION OUTPUT (MODULE 7)
        ==================================== */}
        {(job.executionOutput || job.execution_output) && (
          <div className="card" style={{ gridColumn: '1 / -1', marginBottom: 20 }}>
            <div className="card-header">
              <div className="card-title-group">
                <Cpu size={20} className="text-green-accent" />
                <h2 className="card-title">Controlled Workload Execution Output</h2>
              </div>
              <span className="badge-carbon status-low">Status: Verified Execution</span>
            </div>
            <div className="card-body">
              <pre style={{
                background: '#0f172a',
                color: '#38bdf8',
                padding: '16px',
                borderRadius: '8px',
                fontSize: '12px',
                fontFamily: 'monospace',
                overflowX: 'auto',
                maxHeight: '260px'
              }}>
                {typeof (job.executionOutput || job.execution_output) === 'string'
                  ? JSON.stringify(JSON.parse(job.executionOutput || job.execution_output), null, 2)
                  : JSON.stringify(job.executionOutput || job.execution_output, null, 2)}
              </pre>
            </div>
          </div>
        )}

        {/* ====================================
            EXECUTION TIMELINE
        ==================================== */}

        <div className="card timeline-card">

          <div className="card-header">

            <h2 className="card-title">
              Execution Lifecycle Timeline
            </h2>

          </div>


          <div className="card-body">

            <div className="timeline-container">

              {timelineSteps.map((step, idx) => {

                const isStepCompleted =
                  idx < activeStepIdx;

                const isStepCurrent =
                  idx + 1 === activeStepIdx;


                return (

                  <div
                    key={step.key}
                    className={`
                      timeline-step
                      ${isStepCompleted ? 'step-completed' : ''}
                      ${isStepCurrent ? 'step-current' : ''}
                    `}
                  >

                    <div className="timeline-icon-box">

                      {isStepCompleted ? (

                        <CheckCircle2
                          size={18}
                          className="step-icon-done"
                        />

                      ) : (

                        <span className="step-number">
                          {idx + 1}
                        </span>

                      )}

                    </div>


                    <div className="timeline-content">

                      <h4 className="step-title">
                        {step.title}
                      </h4>

                      <p className="step-desc">
                        {step.desc}
                      </p>

                    </div>


                    {idx < timelineSteps.length - 1 && (

                      <div className="timeline-connector" />

                    )}

                  </div>

                );

              })}

            </div>

          </div>

        </div>

      </div>

    </div>

  );

}
