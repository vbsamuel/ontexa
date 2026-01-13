"""
OnTexa Observability & Monitoring System

Comprehensive monitoring, metrics collection, distributed tracing,
and performance analytics for the AI orchestrator.
"""

import structlog
import logging
import time
import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Callable
from dataclasses import dataclass, field, asdict
from collections import defaultdict, deque
from functools import wraps
import os
import asyncio


# ============================================================================
# STRUCTURED LOGGING SETUP
# ============================================================================

def setup_structured_logging(log_level: str = "INFO", json_logs: bool = True):
    """
    Configure structured logging with JSON output for production.

    Args:
        log_level: Logging level (DEBUG, INFO, WARNING, ERROR)
        json_logs: Output logs in JSON format for log aggregation
    """
    processors = [
        structlog.stdlib.filter_by_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.StackInfoRenderer(),
        structlog.dev.set_exc_info,
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
    ]

    if json_logs:
        processors.append(structlog.processors.JSONRenderer())
    else:
        processors.append(structlog.dev.ConsoleRenderer())

    structlog.configure(
        processors=processors,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Configure stdlib logging
    logging.basicConfig(
        format="%(message)s",
        level=getattr(logging, log_level.upper()),
        force=True
    )

    return structlog.get_logger()


logger = setup_structured_logging(
    log_level=os.getenv("LOG_LEVEL", "INFO"),
    json_logs=os.getenv("JSON_LOGS", "true").lower() == "true"
)


# ============================================================================
# METRICS COLLECTION
# ============================================================================

@dataclass
class MetricPoint:
    """Single metric measurement."""
    timestamp: float
    value: float
    tags: Dict[str, str] = field(default_factory=dict)


@dataclass
class LatencyMetrics:
    """Latency statistics."""
    count: int
    min: float
    max: float
    mean: float
    p50: float
    p95: float
    p99: float

    def to_dict(self) -> Dict:
        return asdict(self)


class MetricsCollector:
    """
    High-performance metrics collection with statistical aggregation.
    Thread-safe and optimized for high-throughput workloads.
    """

    def __init__(self, max_history: int = 10000):
        self.max_history = max_history
        self.counters: Dict[str, int] = defaultdict(int)
        self.gauges: Dict[str, float] = {}
        self.histograms: Dict[str, deque] = defaultdict(lambda: deque(maxlen=max_history))
        self.timeseries: Dict[str, deque] = defaultdict(lambda: deque(maxlen=max_history))
        self._lock = asyncio.Lock()

    async def increment(self, metric: str, value: int = 1, tags: Dict = None):
        """Increment a counter."""
        key = self._make_key(metric, tags)
        async with self._lock:
            self.counters[key] += value

    async def gauge(self, metric: str, value: float, tags: Dict = None):
        """Set a gauge value."""
        key = self._make_key(metric, tags)
        async with self._lock:
            self.gauges[key] = value
            self.timeseries[key].append(MetricPoint(time.time(), value, tags or {}))

    async def histogram(self, metric: str, value: float, tags: Dict = None):
        """Record a histogram value (for latency, size, etc.)."""
        key = self._make_key(metric, tags)
        async with self._lock:
            self.histograms[key].append(value)

    def get_latency_stats(self, metric: str, tags: Dict = None) -> Optional[LatencyMetrics]:
        """Calculate latency statistics from histogram."""
        key = self._make_key(metric, tags)
        values = list(self.histograms.get(key, []))

        if not values:
            return None

        sorted_values = sorted(values)
        count = len(sorted_values)

        return LatencyMetrics(
            count=count,
            min=sorted_values[0],
            max=sorted_values[-1],
            mean=sum(sorted_values) / count,
            p50=self._percentile(sorted_values, 0.50),
            p95=self._percentile(sorted_values, 0.95),
            p99=self._percentile(sorted_values, 0.99),
        )

    def get_counter(self, metric: str, tags: Dict = None) -> int:
        """Get counter value."""
        key = self._make_key(metric, tags)
        return self.counters.get(key, 0)

    def get_gauge(self, metric: str, tags: Dict = None) -> Optional[float]:
        """Get gauge value."""
        key = self._make_key(metric, tags)
        return self.gauges.get(key)

    def get_all_metrics(self) -> Dict[str, Any]:
        """Get all metrics as a dictionary."""
        return {
            "counters": dict(self.counters),
            "gauges": dict(self.gauges),
            "latencies": {
                k: self.get_latency_stats(k).to_dict() if self.get_latency_stats(k) else None
                for k in self.histograms.keys()
            }
        }

    def _make_key(self, metric: str, tags: Dict = None) -> str:
        """Create metric key with tags."""
        if not tags:
            return metric
        tag_str = ",".join(f"{k}={v}" for k, v in sorted(tags.items()))
        return f"{metric}[{tag_str}]"

    @staticmethod
    def _percentile(sorted_values: List[float], p: float) -> float:
        """Calculate percentile from sorted values."""
        if not sorted_values:
            return 0.0
        k = (len(sorted_values) - 1) * p
        f = int(k)
        c = f + 1
        if c >= len(sorted_values):
            return sorted_values[-1]
        return sorted_values[f] + (k - f) * (sorted_values[c] - sorted_values[f])


# Global metrics collector
metrics = MetricsCollector()


# ============================================================================
# PERFORMANCE MONITORING
# ============================================================================

def track_latency(metric_name: str, tags: Dict = None):
    """
    Decorator to track function latency.

    Usage:
        @track_latency("search_query", tags={"type": "semantic"})
        async def search(query):
            ...
    """
    def decorator(func: Callable):
        @wraps(func)
        async def async_wrapper(*args, **kwargs):
            start_time = time.time()
            error = None
            try:
                result = await func(*args, **kwargs)
                return result
            except Exception as e:
                error = type(e).__name__
                raise
            finally:
                latency = (time.time() - start_time) * 1000  # Convert to ms
                final_tags = {**(tags or {}), "status": "error" if error else "success"}
                if error:
                    final_tags["error_type"] = error
                await metrics.histogram(metric_name, latency, final_tags)

                logger.info(
                    f"{metric_name}_completed",
                    latency_ms=latency,
                    status="error" if error else "success",
                    error=error,
                    **final_tags
                )

        @wraps(func)
        def sync_wrapper(*args, **kwargs):
            start_time = time.time()
            error = None
            try:
                result = func(*args, **kwargs)
                return result
            except Exception as e:
                error = type(e).__name__
                raise
            finally:
                latency = (time.time() - start_time) * 1000
                final_tags = {**(tags or {}), "status": "error" if error else "success"}
                if error:
                    final_tags["error_type"] = error
                # Sync version - can't await
                asyncio.create_task(metrics.histogram(metric_name, latency, final_tags))

                logger.info(
                    f"{metric_name}_completed",
                    latency_ms=latency,
                    status="error" if error else "success",
                    error=error,
                    **final_tags
                )

        return async_wrapper if asyncio.iscoroutinefunction(func) else sync_wrapper

    return decorator


# ============================================================================
# DISTRIBUTED TRACING
# ============================================================================

@dataclass
class Span:
    """Trace span for distributed tracing."""
    trace_id: str
    span_id: str
    parent_span_id: Optional[str]
    operation: str
    start_time: float
    end_time: Optional[float] = None
    tags: Dict[str, Any] = field(default_factory=dict)
    logs: List[Dict] = field(default_factory=list)

    def finish(self):
        """Mark span as finished."""
        self.end_time = time.time()

    def log(self, event: str, **kwargs):
        """Add a log event to the span."""
        self.logs.append({
            "timestamp": time.time(),
            "event": event,
            **kwargs
        })

    def duration_ms(self) -> float:
        """Get span duration in milliseconds."""
        if self.end_time:
            return (self.end_time - self.start_time) * 1000
        return (time.time() - self.start_time) * 1000

    def to_dict(self) -> Dict:
        """Convert span to dictionary."""
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "operation": self.operation,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": self.duration_ms(),
            "tags": self.tags,
            "logs": self.logs,
        }


class Tracer:
    """Simple distributed tracer."""

    def __init__(self):
        self.active_traces: Dict[str, List[Span]] = defaultdict(list)
        self.completed_traces: deque = deque(maxlen=1000)

    def start_span(self, operation: str, trace_id: str = None, parent_span_id: str = None, **tags) -> Span:
        """Start a new span."""
        import uuid

        if not trace_id:
            trace_id = str(uuid.uuid4())

        span = Span(
            trace_id=trace_id,
            span_id=str(uuid.uuid4()),
            parent_span_id=parent_span_id,
            operation=operation,
            start_time=time.time(),
            tags=tags
        )

        self.active_traces[trace_id].append(span)

        logger.debug(
            "span_started",
            trace_id=trace_id,
            span_id=span.span_id,
            operation=operation,
            **tags
        )

        return span

    def finish_span(self, span: Span):
        """Finish a span."""
        span.finish()

        logger.debug(
            "span_finished",
            trace_id=span.trace_id,
            span_id=span.span_id,
            operation=span.operation,
            duration_ms=span.duration_ms()
        )

        # If this is the root span (no parent), move trace to completed
        if span.parent_span_id is None:
            trace_spans = self.active_traces.get(span.trace_id, [])
            if trace_spans:
                self.completed_traces.append(trace_spans)
                del self.active_traces[span.trace_id]

    def get_trace(self, trace_id: str) -> List[Span]:
        """Get all spans for a trace."""
        return self.active_traces.get(trace_id, []) or [
            spans for spans in self.completed_traces if spans and spans[0].trace_id == trace_id
        ]


# Global tracer
tracer = Tracer()


# ============================================================================
# HEALTH MONITORING
# ============================================================================

@dataclass
class HealthStatus:
    """Health check result."""
    healthy: bool
    status: str  # "healthy", "degraded", "unhealthy"
    checks: Dict[str, Dict[str, Any]]
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict:
        return asdict(self)


class HealthMonitor:
    """Monitor system health with dependency checks."""

    def __init__(self):
        self.checks: Dict[str, Callable] = {}

    def register_check(self, name: str, check_func: Callable):
        """Register a health check function."""
        self.checks[name] = check_func

    async def check_health(self) -> HealthStatus:
        """Run all health checks."""
        results = {}
        all_healthy = True
        has_degraded = False

        for name, check_func in self.checks.items():
            try:
                if asyncio.iscoroutinefunction(check_func):
                    result = await check_func()
                else:
                    result = check_func()

                results[name] = {
                    "status": "ok" if result else "error",
                    "healthy": result,
                }

                if not result:
                    has_degraded = True
            except Exception as e:
                results[name] = {
                    "status": "error",
                    "healthy": False,
                    "error": str(e),
                }
                all_healthy = False

        # Determine overall status
        if all_healthy:
            status = "healthy"
        elif has_degraded and not all_healthy:
            status = "unhealthy"
        else:
            status = "degraded"

        return HealthStatus(
            healthy=all_healthy,
            status=status,
            checks=results
        )


# Global health monitor
health_monitor = HealthMonitor()


# ============================================================================
# QUERY PERFORMANCE ANALYZER
# ============================================================================

@dataclass
class QueryAnalysis:
    """Analysis of query performance."""
    query: str
    total_latency_ms: float
    search_latency_ms: float
    ranking_latency_ms: float
    results_count: int
    avg_relevance: float
    quality_score: float
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict:
        return asdict(self)


class PerformanceAnalyzer:
    """Analyze and track query performance."""

    def __init__(self, history_size: int = 10000):
        self.query_history: deque = deque(maxlen=history_size)
        self.slow_queries: deque = deque(maxlen=100)  # Track slowest queries
        self.slow_threshold_ms = float(os.getenv("SLOW_QUERY_THRESHOLD_MS", "5000"))

    def record_query(self, analysis: QueryAnalysis):
        """Record query performance."""
        self.query_history.append(analysis)

        # Track slow queries
        if analysis.total_latency_ms > self.slow_threshold_ms:
            self.slow_queries.append(analysis)
            logger.warning(
                "slow_query_detected",
                query=analysis.query[:100],
                latency_ms=analysis.total_latency_ms,
                threshold_ms=self.slow_threshold_ms
            )

    def get_statistics(self, last_n: int = 1000) -> Dict:
        """Get performance statistics."""
        recent = list(self.query_history)[-last_n:]

        if not recent:
            return {}

        latencies = [q.total_latency_ms for q in recent]
        relevances = [q.avg_relevance for q in recent]

        return {
            "total_queries": len(recent),
            "avg_latency_ms": sum(latencies) / len(latencies),
            "p95_latency_ms": self._percentile(sorted(latencies), 0.95),
            "p99_latency_ms": self._percentile(sorted(latencies), 0.99),
            "avg_relevance": sum(relevances) / len(relevances) if relevances else 0,
            "slow_queries_count": len(self.slow_queries),
        }

    @staticmethod
    def _percentile(sorted_values: List[float], p: float) -> float:
        if not sorted_values:
            return 0.0
        k = (len(sorted_values) - 1) * p
        f = int(k)
        c = f + 1
        if c >= len(sorted_values):
            return sorted_values[-1]
        return sorted_values[f] + (k - f) * (sorted_values[c] - sorted_values[f])


# Global performance analyzer
performance_analyzer = PerformanceAnalyzer()


# ============================================================================
# EXPORT FUNCTIONS
# ============================================================================

def get_all_metrics() -> Dict[str, Any]:
    """Get all collected metrics."""
    return {
        "metrics": metrics.get_all_metrics(),
        "performance": performance_analyzer.get_statistics(),
        "timestamp": datetime.now().isoformat(),
    }


__all__ = [
    "logger",
    "metrics",
    "tracer",
    "health_monitor",
    "performance_analyzer",
    "track_latency",
    "setup_structured_logging",
    "get_all_metrics",
    "Span",
    "QueryAnalysis",
    "HealthStatus",
]
