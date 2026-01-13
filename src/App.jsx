import React, { useEffect, useState } from 'react'
import axios from 'axios'
import './App.css'

const QUICK_PROMPTS = [
  'Neurodegeneration datasets with MRI + genetics',
  'Single-cell atlases for lung fibrosis',
  'Parkinson biomarkers across cohorts',
  'ALS clinical trials + omics overlap',
]

const buildTruthVector = (dataset, terms = []) => {
  if (!dataset || terms.length === 0) return []
  const haystack = [
    dataset.title,
    dataset.summary,
    dataset.organism,
    dataset.platform,
    ...(dataset.reasons || []),
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()

  return terms.map((term) => ({
    term,
    present: haystack.includes(term),
  }))
}

const getQualityTier = (score) => {
  if (score === null || score === undefined) return 'unknown'
  if (score >= 75) return 'high'
  if (score >= 55) return 'good'
  return 'review'
}

const getQualityLabel = (score) => {
  if (score === null || score === undefined) return 'Unknown'
  if (score >= 75) return 'High quality'
  if (score >= 55) return 'Good quality'
  return 'Review needed'
}

const buildQualitySignal = (dataset = {}, details = {}) => {
  const explicitScore =
    dataset?.quality_score !== undefined && dataset?.quality_score !== null
      ? Math.round(dataset.quality_score)
      : null
  if (explicitScore !== null) {
    return {
      score: explicitScore,
      source: 'model',
      tier: getQualityTier(explicitScore),
      label: getQualityLabel(explicitScore),
    }
  }

  let score = 0
  let signals = 0
  const sampleCount = dataset?.sample_count || dataset?.samples || details?.sample_count
  if (sampleCount) {
    signals += 1
    if (sampleCount >= 200) score += 40
    else if (sampleCount >= 100) score += 34
    else if (sampleCount >= 50) score += 28
    else if (sampleCount >= 20) score += 20
    else if (sampleCount >= 10) score += 12
    else score += 6
  }

  const columnCount = details?.columns?.length
  if (columnCount) {
    signals += 1
    if (columnCount >= 60) score += 30
    else if (columnCount >= 30) score += 24
    else if (columnCount >= 15) score += 18
    else if (columnCount >= 5) score += 12
    else score += 6
  }

  const platformCount = details?.platforms?.length || (dataset?.platform ? 1 : 0)
  if (platformCount) {
    signals += 1
    score += 10
  }

  const reasonsCount = dataset?.reasons?.length || 0
  if (reasonsCount) {
    signals += 1
    score += Math.min(20, reasonsCount * 4)
  }

  if (signals === 0) {
    return { score: null, source: 'none', tier: 'unknown', label: 'Unknown' }
  }

  score = Math.min(100, score)
  return {
    score,
    source: 'heuristic',
    tier: getQualityTier(score),
    label: getQualityLabel(score),
  }
}

function App() {
  const [question, setQuestion] = useState('')
  const [results, setResults] = useState(null)
  const [loading, setLoading] = useState(false)
  const [resultView, setResultView] = useState('sanitized') // 'sanitized' or 'raw'
  const [vaultItems, setVaultItems] = useState([])
  const [savingVault, setSavingVault] = useState(false)
  const [vaultNotice, setVaultNotice] = useState('')
  const [vaultTags, setVaultTags] = useState('')
  const [selectedDatasets, setSelectedDatasets] = useState(new Set())
  const [activeDatasetId, setActiveDatasetId] = useState('')
  const [datasetDetails, setDatasetDetails] = useState({})
  const [selectedColumns, setSelectedColumns] = useState({})
  const [loadingDetails, setLoadingDetails] = useState(false)
  const [searchMode, setSearchMode] = useState('conclusion')
  const [showTrace, setShowTrace] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [columnFilter, setColumnFilter] = useState('')

  // Derived values
  const steps = Array.isArray(results?.steps) ? results.steps : []
  const agentsUsed = [...new Set(steps.map((step) => step.agent).filter(Boolean))]
  const datasets = results?.datasets || []
  const activeDetails = activeDatasetId ? datasetDetails[activeDatasetId] : null
  const filteredColumns = activeDetails?.columns
    ? activeDetails.columns.filter((column) => column.toLowerCase().includes(columnFilter.toLowerCase()))
    : []
  const activeDataset = datasets.find((dataset) => dataset.id === activeDatasetId)
  const selectedDatasetList = datasets.filter((dataset) => selectedDatasets.has(dataset.id))
  const requiredTerms = question
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((token) => token.length > 3)
    .slice(0, 5)
  const activeTruthVector = buildTruthVector(activeDataset, requiredTerms)
  const activeQualitySignal = buildQualitySignal(activeDataset, activeDetails || {})

  const fetchVault = async () => {
    try {
      const response = await axios.get('http://localhost:8084/vault/list')
      setVaultItems(response.data.items || [])
    } catch (error) {
      console.error('Vault error:', error)
    }
  }

  useEffect(() => {
    fetchVault()
  }, [])

  useEffect(() => {
    setSelectedDatasets(new Set())
    setActiveDatasetId('')
    setDatasetDetails({})
    setSelectedColumns({})
  }, [results?.id])

  const handleSearch = async (e) => {
    e.preventDefault()
    if (!question.trim()) {
      return
    }
    setLoading(true)

    try {
      const response = await axios.post('http://localhost:8084/workflow/execute', {
        question: question,
        search_mode: searchMode,
        agents: ['SearchAgent', 'RankingAgent', 'SynthesisAgent'],
      })
      setResults(response.data)
    } catch (error) {
      console.error('Error:', error)
      alert('Error executing workflow: ' + error.message)
    } finally {
      setLoading(false)
    }
  }

  const handleSaveToVault = async () => {
    const selected = results?.datasets?.filter((dataset) => selectedDatasets.has(dataset.id)) || []
    if (!selected.length) {
      setVaultNotice('No datasets to save yet.')
      return
    }
    setSavingVault(true)
    try {
      await axios.post('http://localhost:8084/vault/save', {
        question,
        datasets: selected.map((dataset) => ({
          ...dataset,
          selected_columns: selectedColumns[dataset.id] || [],
        })),
        tags: vaultTags
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean),
      })
      setVaultNotice('Saved to vault.')
      setVaultTags('')
      await fetchVault()
    } catch (error) {
      console.error('Vault save error:', error)
      setVaultNotice('Vault save failed.')
    } finally {
      setSavingVault(false)
      setTimeout(() => setVaultNotice(''), 3000)
    }
  }

  const toggleDataset = (datasetId) => {
    setSelectedDatasets((prev) => {
      const next = new Set(prev)
      if (next.has(datasetId)) {
        next.delete(datasetId)
      } else {
        next.add(datasetId)
      }
      return next
    })
  }

  const loadDatasetDetails = async (dataset) => {
    if (!dataset?.id) return
    setActiveDatasetId(dataset.id)
    setColumnFilter('')
    if (datasetDetails[dataset.id]) return
    try {
      setLoadingDetails(true)
      const response = await axios.get('http://localhost:8084/dataset/details', {
        params: { accession: dataset.id },
      })
      const details = response.data.details || {}
      setDatasetDetails((prev) => ({ ...prev, [dataset.id]: details }))
    } catch (error) {
      console.error('Dataset details error:', error)
    } finally {
      setLoadingDetails(false)
    }
  }

  const toggleColumn = (datasetId, column) => {
    setSelectedColumns((prev) => {
      const current = new Set(prev[datasetId] || [])
      if (current.has(column)) {
        current.delete(column)
      } else {
        current.add(column)
      }
      return { ...prev, [datasetId]: Array.from(current) }
    })
  }

  const selectAllColumns = (datasetId, columns = []) => {
    setSelectedColumns((prev) => ({ ...prev, [datasetId]: columns }))
  }

  const clearColumns = (datasetId) => {
    setSelectedColumns((prev) => ({ ...prev, [datasetId]: [] }))
  }

  const handleDownloadSelection = () => {
    if (!selectedDatasetList.length) {
      setVaultNotice('Select datasets to download.')
      return
    }

    // Create a summary text file with download links for all selected datasets
    const summaryLines = [
      '# OnTexa Dataset Selection',
      `# Query: ${question}`,
      `# Date: ${new Date().toISOString()}`,
      `# Selected ${selectedDatasetList.length} dataset(s)`,
      '',
      '## Download Links',
      ''
    ]

    selectedDatasetList.forEach((dataset, idx) => {
      summaryLines.push(`${idx + 1}. ${dataset.id} - ${dataset.title || 'Untitled'}`)
      summaryLines.push(`   GEO Page: ${dataset.url || `https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=${dataset.id}`}`)
      summaryLines.push(`   Series Matrix: https://ftp.ncbi.nlm.nih.gov/geo/series/${dataset.id.slice(0, -3)}nnn/${dataset.id}/matrix/${dataset.id}_series_matrix.txt.gz`)
      summaryLines.push(`   Supplementary Data: https://www.ncbi.nlm.nih.gov/geo/download/?acc=${dataset.id}&format=file`)
      if (selectedColumns[dataset.id]?.length) {
        summaryLines.push(`   Selected columns: ${selectedColumns[dataset.id].join(', ')}`)
      }
      summaryLines.push('')
    })

    const blob = new Blob([summaryLines.join('\n')], { type: 'text/plain' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `ontexa-datasets-${Date.now()}.txt`
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)

    setVaultNotice('Download links saved! Opening first dataset...')
    // Open the first dataset's supplementary data page
    if (selectedDatasetList[0]) {
      window.open(`https://www.ncbi.nlm.nih.gov/geo/download/?acc=${selectedDatasetList[0].id}&format=file`, '_blank')
    }
  }

  // Helper to render observation data
  const renderObservation = (observation) => {
    if (!observation) return null

    // If it's an array of datasets
    if (Array.isArray(observation)) {
      return (
        <div className="dataset-grid">
          {observation.map((item, idx) => (
            <div key={idx} className="dataset-card">
              <div className="dataset-title">{item.name || item.title || `Dataset ${idx + 1}`}</div>
              <div className="dataset-meta">
                {item.organism && <span>Organism: {item.organism}</span>}
                {(item.sample_count || item.samples) && (
                  <span>Samples: {item.sample_count || item.samples}</span>
                )}
                {item.platform && <span>Platform: {item.platform}</span>}
              </div>
              {item.relevance !== undefined && (
                <div className="dataset-relevance">
                  ⭐ Relevance: {(item.relevance * 100).toFixed(0)}%
                </div>
              )}
              {item.reasons && (
                <div className="dataset-reasons">
                  {item.reasons.slice(0, 3).map((reason) => (
                    <span key={reason}>{reason}</span>
                  ))}
                </div>
              )}
              {item.url && (
                <a className="dataset-link" href={item.url} target="_blank" rel="noreferrer">
                  View in GEO
                </a>
              )}
            </div>
          ))}
        </div>
      )
    }

    if (Array.isArray(observation.datasets)) {
      return renderObservation(observation.datasets)
    }

    // If it's a string
    if (typeof observation === 'string') {
      return <div className="step-observation">{observation}</div>
    }

    // If it's an object, show key info
    if (typeof observation === 'object') {
      return (
        <div className="step-observation">
          {Object.entries(observation).map(([key, value]) => (
            <div key={key}>
              <strong>{key}:</strong> {JSON.stringify(value)}
            </div>
          ))}
        </div>
      )
    }

    return null
  }

  // Format timestamp
  const formatTime = (timestamp) => {
    if (!timestamp) return ''
    try {
      const date = new Date(timestamp)
      return date.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    } catch {
      return ''
    }
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">🧬</div>
          <div>
            <h1>OnTexa</h1>
            <p>AI-powered biomedical data discovery</p>
          </div>
        </div>
      </header>

      <main className="layout">
        <section className="workbench">
          <div className="panel-header">
            <h2>Research workbench</h2>
            <span className="panel-meta">Prompt · stage · export</span>
          </div>

          <div className="workbench-intro">
            <p>
              Run discovery, inspect ranked datasets, then save or download a curated bundle.
            </p>
          </div>

          <form className="search-form" onSubmit={handleSearch}>
            <label className="field">
              <span>Prompt</span>
              <textarea
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ask about biomedical datasets, cohorts, modalities..."
                rows={3}
                disabled={loading}
              />
            </label>
            <label className="field field-inline">
              <span>Search scope</span>
              <select value={searchMode} onChange={(e) => setSearchMode(e.target.value)} disabled={loading}>
                <option value="conclusion">Title + abstract + conclusion</option>
                <option value="summary">Title + abstract</option>
                <option value="title">Title only</option>
                <option value="author">Author</option>
                <option value="institution">Institution</option>
              </select>
            </label>
            <div className="actions">
              <button className="primary" type="submit" disabled={loading}>
                {loading ? 'Orchestrating...' : 'Run discovery'}
              </button>
              <button className="ghost" type="button" disabled={savingVault || loading} onClick={handleSaveToVault}>
                {savingVault ? 'Saving...' : 'Save to vault'}
              </button>
            </div>
            <label className="field field-inline">
              <span>Tags</span>
              <input
                type="text"
                value={vaultTags}
                onChange={(e) => setVaultTags(e.target.value)}
                placeholder="e.g. parkinson, frontal lobe, rna-seq"
                disabled={savingVault || loading}
              />
            </label>
            {vaultNotice && <div className="vault-notice">{vaultNotice}</div>}
          </form>

          <div className="chips">
            {QUICK_PROMPTS.map((prompt) => (
              <button
                key={prompt}
                type="button"
                className="chip"
                onClick={() => setQuestion(prompt)}
                disabled={loading}
              >
                {prompt}
              </button>
            ))}
          </div>
        </section>

        <section className="canvas">
          <div className="canvas-header">
            <h2>Data Canvas</h2>
            <span className="panel-meta">{loading ? 'Synthesizing' : 'Ready'}</span>
          </div>

          <div className="canvas-grid">
            <div className="canvas-card">
              <h3>Session</h3>
              <p>{results?.id ? `#${results.id.slice(0, 8)}` : 'Awaiting run'}</p>
            </div>
            <div className="canvas-card">
              <h3>Status</h3>
              <p>{results?.status || (loading ? 'Running' : 'Idle')}</p>
            </div>
            <div className="canvas-card">
              <h3>Agents</h3>
              <p>{agentsUsed.length ? agentsUsed.join(' · ') : 'Search · Rank · Synthesize'}</p>
            </div>
            <div className="canvas-card">
              <h3>Datasets</h3>
              <p>
                {datasets.length
                  ? `${selectedDatasets.size} selected · ${datasets.length} ranked`
                  : 'No results yet'}
              </p>
            </div>
          </div>

          <div className="results">
            <div className="results-header">
              <div>
                <h3>Ranked datasets</h3>
                {requiredTerms.length > 0 && (
                  <div className="required-terms">
                    <span>Required terms:</span>
                    {requiredTerms.map((term) => (
                      <span key={term}>{term}</span>
                    ))}
                  </div>
                )}
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '1rem' }}>
                {results && (
                  <div className="view-toggle-buttons">
                    <button
                      className={`ghost small ${resultView === 'sanitized' ? 'active' : ''}`}
                      onClick={() => setResultView('sanitized')}
                    >
                      Sanitized
                    </button>
                    <button
                      className={`ghost small ${resultView === 'raw' ? 'active' : ''}`}
                      onClick={() => setResultView('raw')}
                    >
                      Raw JSON
                    </button>
                    <button className="ghost small" onClick={() => setShowTrace((prev) => !prev)}>
                      {showTrace ? 'Hide trace' : 'Show trace'}
                    </button>
                  </div>
                )}
                <span>{datasets.length ? `${datasets.length} datasets` : `${steps.length} steps`}</span>
              </div>
            </div>
            <div className={`results-body ${results ? 'active' : ''}`}>
              {!results ? (
                <div className="empty-state">
                  <p>Run a query to hydrate the canvas with ranked datasets.</p>
                  <p className="muted">Your agents will surface sources, relevance, and synthesis notes.</p>
                </div>
              ) : resultView === 'sanitized' ? (
                <div className="agent-steps">
                  {datasets.length > 0 && (
                    <div className="dataset-table-wrap">
                      <div className="dataset-table">
                        <div className="dataset-row header">
                          <div>Select</div>
                          <div>Accession</div>
                          <div>Title</div>
                          <div>Organism</div>
                          <div>Samples</div>
                          <div>Platform</div>
                          <div>Relevance</div>
                          <div>Quality</div>
                          <div>Truth</div>
                          <div>Actions</div>
                        </div>
                        {datasets.map((item, idx) => (
                          <React.Fragment key={idx}>
                            {(() => {
                              const truthVector = buildTruthVector(item, requiredTerms)
                              const truthScore = truthVector.filter((entry) => entry.present).length
                              const qualitySignal = buildQualitySignal(item, datasetDetails[item.id] || {})
                              return (
                                <div
                                  className={`dataset-row ${activeDatasetId === item.id ? 'active' : ''}`}
                                  onClick={() => loadDatasetDetails(item)}
                                >
                                  <div onClick={(e) => e.stopPropagation()}>
                                    <input
                                      type="checkbox"
                                      checked={selectedDatasets.has(item.id)}
                                      onChange={() => toggleDataset(item.id)}
                                    />
                                  </div>
                                  <div className="mono">{item.id}</div>
                                  <div className="title">{item.title || item.id}</div>
                                  <div>{item.organism || '-'}</div>
                                  <div>{item.sample_count || item.samples || '-'}</div>
                                  <div>{item.platform || '-'}</div>
                                  <div>
                                    {item.relevance !== undefined
                                      ? `${Math.min(Math.round(item.relevance * 100), 100)}%`
                                      : '-'}
                                  </div>
                                  <div>
                                    {qualitySignal.score === null ? (
                                      <span className="quality-pill quality-pill--unknown">Unknown</span>
                                    ) : (
                                      <span className={`quality-pill quality-pill--${qualitySignal.tier}`}>
                                        {qualitySignal.label.split(' ')[0]} {Math.min(qualitySignal.score, 100)}
                                      </span>
                                    )}
                                  </div>
                                  <div className="truth-score">
                                    {truthVector.length ? `${truthScore}/${truthVector.length}` : '-'}
                                  </div>
                                  <div className="row-actions" onClick={(e) => e.stopPropagation()}>
                                    <button className="ghost small" type="button" onClick={() => loadDatasetDetails(item)}>
                                      Details
                                    </button>
                                    <a
                                      className="dataset-link"
                                      href={`https://www.ncbi.nlm.nih.gov/geo/download/?acc=${item.id}&format=file`}
                                      target="_blank"
                                      rel="noreferrer"
                                      title="Download dataset files"
                                    >
                                      Download
                                    </a>
                                    {item.url && (
                                      <a className="dataset-link" href={item.url} target="_blank" rel="noreferrer">
                                        GEO
                                      </a>
                                    )}
                                  </div>
                                </div>
                              )
                            })()}
                            {activeDatasetId === item.id && (item.reasons?.length > 0 || item.summary) && (
                              <div className="dataset-reasoning">
                                <div className="reasoning-header">
                                  <strong>Why this dataset matches your query:</strong>
                                </div>
                                {item.reasons?.length > 0 && (
                                  <ul className="reasoning-list">
                                    {item.reasons.map((reason, ridx) => (
                                      <li key={ridx}>{reason}</li>
                                    ))}
                                  </ul>
                                )}
                                {item.summary && (
                                  <div className="reasoning-summary">
                                    <strong>Summary:</strong>
                                    <p>{item.summary.substring(0, 300)}...</p>
                                  </div>
                                )}
                                {item.quality_score !== undefined && (
                                  <div className="reasoning-quality">
                                    <strong>Quality Score:</strong> {Math.min(item.quality_score, 100)}/100
                                    {item.quality_score >= 70 && ' - High quality dataset'}
                                    {item.quality_score >= 50 && item.quality_score < 70 && ' - Good quality dataset'}
                                    {item.quality_score < 50 && ' - Review carefully'}
                                  </div>
                                )}
                              </div>
                            )}
                          </React.Fragment>
                        ))}
                      </div>
                    </div>
                  )}
                  {datasets.length === 0 && (
                    <div className="empty-state">
                      <p>No datasets matched the strict criteria.</p>
                      <p className="muted">Try broader scope or adjust the query.</p>
                    </div>
                  )}
                  {showTrace &&
                    steps.map((step, index) => (
                      <div key={index} className="agent-step">
                        <div className="step-header">
                          <span className="step-agent">{step.agent || 'Agent'}</span>
                          <span className="step-timestamp">{formatTime(step.timestamp)}</span>
                        </div>
                        {step.thought && <div className="step-thought">💭 {step.thought}</div>}
                        {step.action && step.action !== 'DONE' && (
                          <div className="step-action">{step.action}</div>
                        )}
                        {step.observation && renderObservation(step.observation)}
                      </div>
                    ))}
                </div>
              ) : (
                <pre className="json-view">{JSON.stringify(results, null, 2)}</pre>
              )}
            </div>
          </div>
        </section>

        <section className="detail-panel">
          <div className="panel-header">
            <h2>Dataset details</h2>
            <div className="detail-actions">
              <button className="ghost small" type="button" onClick={handleSaveToVault}>
                Save selection
              </button>
              <button className="ghost small" type="button" onClick={handleDownloadSelection}>
                Download selection
              </button>
            </div>
          </div>
          {!activeDetails ? (
            <div className="empty-state dark">
              <p>Select a dataset to view metadata and columns.</p>
              <p className="muted">Columns are derived from GEO sample metadata.</p>
            </div>
          ) : loadingDetails ? (
            <div className="empty-state dark">
              <p>Loading dataset details...</p>
              <p className="muted">Fetching GEO metadata and columns.</p>
            </div>
          ) : (
            <div className="detail-content">
              <div className="detail-quality">
                <h4>Data quality signals</h4>
                <div className="quality-score">
                  {activeQualitySignal.score === null ? (
                    <span className="quality-pill quality-pill--unknown">Unknown</span>
                  ) : (
                    <span className={`quality-pill quality-pill--${activeQualitySignal.tier}`}>
                      {activeQualitySignal.label}
                    </span>
                  )}
                  {activeQualitySignal.score !== null && (
                    <span>
                      <strong>{Math.min(activeQualitySignal.score, 100)}</strong>/100
                    </span>
                  )}
                  <span className="quality-hint">
                    {activeQualitySignal.source === 'model'
                      ? 'Model score'
                      : activeQualitySignal.source === 'heuristic'
                        ? 'Heuristic score'
                        : 'No signal yet'}
                  </span>
                </div>
                {activeQualitySignal.score !== null && (
                  <div className="quality-meter">
                    <div
                      className="quality-bar"
                      style={{ width: `${Math.min(activeQualitySignal.score, 100)}%` }}
                    />
                  </div>
                )}
                <div className="quality-meta">
                  <div>
                    <strong>Sample count:</strong> {activeDetails?.sample_count || activeDataset?.sample_count || 'Unknown'}
                  </div>
                  <div>
                    <strong>Metadata columns:</strong>{' '}
                    {activeDetails?.columns?.length ? `${activeDetails.columns.length} detected` : 'Not yet parsed'}
                  </div>
                  <div>
                    <strong>Platforms:</strong>{' '}
                    {activeDetails?.platforms?.length
                      ? activeDetails.platforms.join(', ')
                      : activeDataset?.platform || 'Unknown'}
                  </div>
                </div>
              </div>
              <div className="detail-truth">
                <h4>Truth vector</h4>
                {activeTruthVector.length === 0 ? (
                  <p className="muted">No required terms inferred from the query yet.</p>
                ) : (
                  <div className="truth-grid">
                    {activeTruthVector.map((entry) => (
                      <div
                        key={entry.term}
                        className={`truth-item ${entry.present ? 'truth-item--on' : 'truth-item--off'}`}
                      >
                        <span>{entry.term}</span>
                        <strong>{entry.present ? 'Present' : 'Missing'}</strong>
                      </div>
                    ))}
                  </div>
                )}
              </div>
              {activeDataset?.reasons?.length > 0 && (
                <div className="detail-reasoning-card">
                  <h4>Why this dataset is relevant:</h4>
                  <ul className="detail-reasons">
                    {activeDataset.reasons.map((reason, idx) => (
                      <li key={idx}>{reason}</li>
                    ))}
                  </ul>
                  {activeDataset.relevance !== undefined && (
                    <div className="detail-relevance-score">
                      Relevance Score: <strong>{Math.round(activeDataset.relevance * 100)}%</strong>
                      {activeDataset.quality_score !== undefined && (
                        <> | Quality Score: <strong>{activeDataset.quality_score}/100</strong></>
                      )}
                    </div>
                  )}
                </div>
              )}
              <div className="detail-summary">
                <div>
                  <strong>Samples:</strong> {activeDetails.sample_count || 'Unknown'}
                </div>
                {activeDetails.sample_ids?.length > 0 && (
                  <div>
                    <strong>Sample IDs:</strong> {activeDetails.sample_ids.join(', ')}
                  </div>
                )}
                <div>
                  <strong>Platforms:</strong> {activeDetails.platforms?.join(', ') || 'Unknown'}
                </div>
                <div>
                  <strong>Source:</strong>{' '}
                  <a href={activeDetails.source_url} target="_blank" rel="noreferrer">
                    GEO {activeDetails.accession}
                  </a>
                </div>
                {activeDetails.matrix_file_url && (
                  <div>
                    <strong>Series matrix:</strong>{' '}
                    <a href={activeDetails.matrix_file_url} target="_blank" rel="noreferrer">
                      Download matrix
                    </a>
                  </div>
                )}
                {activeDetails.supplement_url && (
                  <div>
                    <strong>Supplementary:</strong>{' '}
                    <a href={activeDetails.supplement_url} target="_blank" rel="noreferrer">
                      View files
                    </a>
                  </div>
                )}
              </div>
              <div className="detail-utility">
                <h4>Useability signals</h4>
                <p>
                  {activeDetails.sample_count
                    ? `Sample size: ${activeDetails.sample_count} (${activeDetails.sample_count >= 20 ? 'analysis-ready' : 'small cohort'})`
                    : 'Sample size unavailable.'}
                </p>
                <p>
                  {activeDetails.columns?.length
                    ? `Metadata columns detected: ${activeDetails.columns.length}. Select columns to carry into your vault.`
                    : 'No metadata columns detected yet.'}
                </p>
              </div>
              <div className="detail-columns">
                <h4>Columns</h4>
                <div className="column-actions">
                  <button
                    className="ghost small"
                    type="button"
                    onClick={() => selectAllColumns(activeDetails.accession, activeDetails.columns || [])}
                  >
                    Select all
                  </button>
                  <button className="ghost small" type="button" onClick={() => clearColumns(activeDetails.accession)}>
                    Clear
                  </button>
                  <button className="ghost small" type="button" onClick={() => setShowAdvanced((prev) => !prev)}>
                    {showAdvanced ? 'Hide advanced' : 'Show advanced'}
                  </button>
                </div>
                <div className="column-filter">
                  <input
                    type="text"
                    value={columnFilter}
                    onChange={(e) => setColumnFilter(e.target.value)}
                    placeholder="Filter columns..."
                  />
                </div>
                {activeDetails.columns?.length ? (
                  <div className="columns-grid">
                    {filteredColumns.map((column) => (
                      <label key={column} className="column-item">
                        <input
                          type="checkbox"
                          checked={(selectedColumns[activeDetails.accession] || []).includes(column)}
                          onChange={() => toggleColumn(activeDetails.accession, column)}
                        />
                        <span>{column}</span>
                      </label>
                    ))}
                  </div>
                ) : (
                  <p className="muted">No column metadata available.</p>
                )}
                {showAdvanced && activeDetails.sample_fields?.length > 0 && (
                  <div className="column-section">
                    <h5>Sample metadata fields</h5>
                    <div className="column-tags">
                      {activeDetails.sample_fields.map((field) => (
                        <span key={field}>{field}</span>
                      ))}
                    </div>
                  </div>
                )}
                {showAdvanced && activeDetails.characteristics?.length > 0 && (
                  <div className="column-section">
                    <h5>Characteristic fields</h5>
                    <div className="column-tags">
                      {activeDetails.characteristics.map((field) => (
                        <span key={field}>{field}</span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
              {activeDetails.sample_preview?.length > 0 && (
                <div className="detail-preview">
                  <h4>Sample preview</h4>
                  <div className="preview-table">
                    <div className="preview-row header">
                      <div>Sample</div>
                      <div>Title</div>
                      <div>Organism</div>
                      <div>Source</div>
                    </div>
                    {activeDetails.sample_preview.map((sample) => (
                      <div key={sample.id} className="preview-row">
                        <div className="mono">{sample.id}</div>
                        <div>{sample.title || '-'}</div>
                        <div>{sample.organism || '-'}</div>
                        <div>{sample.source || '-'}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </section>

        <section className="vault-panel">
          <div className="panel-header">
            <h2>Vault</h2>
            <span className="panel-meta">{vaultItems.length} saved bundles</span>
          </div>
          {vaultItems.length === 0 ? (
            <div className="empty-state dark">
              <p>No saved datasets yet.</p>
              <p className="muted">Run a query and save datasets to reuse later.</p>
            </div>
          ) : (
            <div className="vault-list">
              {vaultItems.map((entry) => (
                <div key={entry.id} className="vault-card">
                  <div className="vault-question">{entry.question}</div>
                  <div className="vault-meta">
                    {entry.created_at && <span>{new Date(entry.created_at).toLocaleString()}</span>}
                    <span>{entry.datasets?.length || 0} datasets</span>
                  </div>
                  {entry.tags?.length > 0 && (
                    <div className="vault-tags">
                      {entry.tags.map((tag) => (
                        <span key={tag}>{tag}</span>
                      ))}
                    </div>
                  )}
                  <div className="vault-datasets">
                    {(entry.datasets || []).map((dataset) => (
                      <div key={dataset.id} className="vault-dataset">
                        <strong>{dataset.id}</strong>
                        {dataset.title && <span className="muted">{dataset.title}</span>}
                        {dataset.url && (
                          <a href={dataset.url} target="_blank" rel="noreferrer" className="dataset-link">
                            View in GEO
                          </a>
                        )}
                      </div>
                    ))}
                  </div>
                  <div style={{ marginTop: '12px', display: 'flex', gap: '8px' }}>
                    <button
                      className="ghost small"
                      onClick={() => {
                        // Create download links file for all datasets in this vault entry
                        const summaryLines = [
                          '# OnTexa Vault Entry',
                          `# Query: ${entry.question}`,
                          `# Saved: ${entry.created_at ? new Date(entry.created_at).toLocaleString() : 'Unknown'}`,
                          `# Datasets: ${entry.datasets?.length || 0}`,
                          entry.tags?.length ? `# Tags: ${entry.tags.join(', ')}` : '',
                          '',
                          '## Download Links',
                          ''
                        ].filter(Boolean)

                        entry.datasets?.forEach((dataset, idx) => {
                          summaryLines.push(`${idx + 1}. ${dataset.id} - ${dataset.title || 'Untitled'}`)
                          summaryLines.push(`   GEO Page: ${dataset.url || `https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=${dataset.id}`}`)
                          summaryLines.push(`   Series Matrix: https://ftp.ncbi.nlm.nih.gov/geo/series/${dataset.id.slice(0, -3)}nnn/${dataset.id}/matrix/${dataset.id}_series_matrix.txt.gz`)
                          summaryLines.push(`   Supplementary Data: https://www.ncbi.nlm.nih.gov/geo/download/?acc=${dataset.id}&format=file`)
                          summaryLines.push('')
                        })

                        const blob = new Blob([summaryLines.join('\n')], { type: 'text/plain' })
                        const url = URL.createObjectURL(blob)
                        const link = document.createElement('a')
                        link.href = url
                        link.download = `ontexa-vault-${entry.id.slice(0, 8)}-datasets.txt`
                        document.body.appendChild(link)
                        link.click()
                        link.remove()
                        URL.revokeObjectURL(url)

                        // Open first dataset
                        if (entry.datasets?.[0]) {
                          window.open(`https://www.ncbi.nlm.nih.gov/geo/download/?acc=${entry.datasets[0].id}&format=file`, '_blank')
                        }
                      }}
                    >
                      Download Datasets
                    </button>
                    <button
                      className="ghost small"
                      onClick={async () => {
                        if (confirm(`Delete vault entry "${entry.question}"?`)) {
                          try {
                            await axios.delete(`http://localhost:8084/vault/delete/${entry.id}`)
                            await fetchVault()
                          } catch (error) {
                            console.error('Delete error:', error)
                            alert('Failed to delete vault entry')
                          }
                        }
                      }}
                    >
                      Delete
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  )
}

export default App
