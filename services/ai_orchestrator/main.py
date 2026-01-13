from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Dict, Optional, Tuple
import os
import json
import uuid
from datetime import datetime
import httpx
from dotenv import load_dotenv
from pathlib import Path
import hashlib
import asyncio
import re
from collections import defaultdict, deque
import time
from neo4j import GraphDatabase
import socket

load_dotenv()

app = FastAPI(title="ONTEXA Orchestrator", version="2.0")

CACHE_DIR = Path(__file__).resolve().parent / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
VAULT_PATH = Path(__file__).resolve().parent / "vault.json"

NEO4J_DRIVER = None
GRAPH_CACHE: Dict[str, Dict] = {}
GRAPH_REL_TYPES: Optional[List[str]] = None
METRICS: Dict[str, deque] = defaultdict(lambda: deque(maxlen=int(os.getenv("METRICS_WINDOW", "500"))))

REQUIRE_ALL_SERVICES = os.getenv("REQUIRE_ALL_SERVICES", "true").lower() == "true"

try:
    from rdkit import Chem
    from rdkit.Chem import Descriptors
    from rdkit.Chem import AllChem
    from rdkit import DataStructs
    RDKit_AVAILABLE = True
except Exception:
    RDKit_AVAILABLE = False

# Add CORS middleware to allow frontend requests
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, specify exact origins
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def record_latency(request, call_next):
    if os.getenv("METRICS_ENABLED", "true").lower() != "true":
        return await call_next(request)
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000.0
    path = request.url.path
    METRICS[path].append(duration_ms)
    return response

# ============================================================================
# LLM INTERFACE LAYER (YOUR CUSTOM IMPLEMENTATION)
# ============================================================================

class LLMInterface:
    """Abstract LLM interface - you choose the backend"""
    async def generate(self, prompt: str, max_tokens: int = 2000) -> str:
        raise NotImplementedError

class OllamaLLM(LLMInterface):
    """Ollama local model support"""
    def __init__(self, base_url: str = "http://localhost:11434", model: str = "mistral"):
        self.base_url = base_url
        self.model = model

    async def generate(self, prompt: str, max_tokens: int = 2000) -> str:
        timeout = float(os.getenv("LLM_TIMEOUT", "60"))
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "num_predict": max_tokens,
                }
            )
        data = response.json()
        return data.get("response", "")

# Initialize LLM (Ollama only, removed DummyLLM)
ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
ollama_model = os.getenv("LLM_MODEL", "qwen2.5vl:7b")
summary_model = os.getenv("LLM_SUMMARY_MODEL", "granite3.2-vision:2b").strip()
llm = OllamaLLM(base_url=ollama_base_url, model=ollama_model)
summary_llm = OllamaLLM(base_url=ollama_base_url, model=summary_model) if summary_model else llm

# ============================================================================
# TOOL REGISTRY (YOUR CUSTOM IMPLEMENTATION)
# ============================================================================

class Tool:
    def __init__(self, name: str, description: str, func, input_schema: Dict):
        self.name = name
        self.description = description
        self.func = func
        self.input_schema = input_schema

class ToolRegistry:
    def __init__(self):
        self.tools = {}

    def register(self, name: str, description: str, func, input_schema: Dict):
        tool = Tool(name, description, func, input_schema)
        self.tools[name] = tool

    async def call(self, tool_name: str, **kwargs) -> Dict:
        if tool_name not in self.tools:
            raise ValueError(f"Tool {tool_name} not found")
        
        tool = self.tools[tool_name]
        try:
            result = await tool.func(**kwargs) if hasattr(tool.func, '__await__') else tool.func(**kwargs)
            return {"status": "success", "result": result}
        except Exception as e:
            return {"status": "error", "error": str(e)}

tools_registry = ToolRegistry()

# ============================================================================
# CHEMBL + PUBCHEM UTILITIES (TRACK 1)
# ============================================================================

def _file_cache_key(prefix: str, payload: Dict) -> Path:
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    return CACHE_DIR / f"{prefix}_{digest}.json"

def _file_cache_get(path: Path) -> Optional[Dict]:
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except Exception:
            return None
    return None

def _file_cache_set(path: Path, payload: Dict) -> None:
    try:
        with path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle)
    except Exception:
        return None

async def _fetch_json(url: str, params: Optional[Dict] = None, retries: int = 2) -> Dict:
    cache_path = _file_cache_key("http", {"url": url, "params": params or {}})
    cached = _file_cache_get(cache_path)
    if cached is not None:
        return cached
    attempt = 0
    while True:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(url, params=params)
        if response.status_code != 429 or attempt >= retries:
            response.raise_for_status()
            data = response.json()
            _file_cache_set(cache_path, data)
            return data
        await asyncio.sleep(0.6 * (attempt + 1))
        attempt += 1

async def _fetch_text(url: str, retries: int = 2) -> str:
    cache_path = _file_cache_key("text", {"url": url})
    cached = _file_cache_get(cache_path)
    if cached is not None and isinstance(cached, dict) and "text" in cached:
        return cached["text"]
    attempt = 0
    while True:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(url)
        if response.status_code != 429 or attempt >= retries:
            response.raise_for_status()
            text = response.text
            _file_cache_set(cache_path, {"text": text})
            return text
        await asyncio.sleep(0.6 * (attempt + 1))
        attempt += 1


def _get_neo4j_driver():
    global NEO4J_DRIVER
    if NEO4J_DRIVER is not None:
        return NEO4J_DRIVER
    host = os.getenv("NEO4J_HOST", "localhost")
    port = os.getenv("NEO4J_PORT", "7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "ontexa_secure_password")
    uri = f"bolt://{host}:{port}"
    NEO4J_DRIVER = GraphDatabase.driver(uri, auth=(user, password))
    return NEO4J_DRIVER


def _neo4j_available() -> bool:
    try:
        driver = _get_neo4j_driver()
        with driver.session() as session:
            session.run("RETURN 1").single()
        return True
    except Exception:
        return False


def _tcp_available(host: str, port: int, timeout: float = 1.2) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _http_available(url: str, timeout: float = 2.0) -> bool:
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url)
        return resp.status_code < 500
    except Exception:
        return False


def _preflight_orchestrator() -> None:
    if not REQUIRE_ALL_SERVICES:
        return
    missing = []
    if not _neo4j_available():
        missing.append("neo4j")
    # Removed Go/Rust service checks - those services have been deleted
    ollama_base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    if not _http_available(f"{ollama_base}/api/tags"):
        missing.append("ollama")
    if missing:
        raise RuntimeError(f"Missing required services: {', '.join(sorted(missing))}")


def _get_relationship_types() -> List[str]:
    global GRAPH_REL_TYPES
    if GRAPH_REL_TYPES is not None:
        return GRAPH_REL_TYPES
    try:
        rows = _run_neo4j_query("CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType", {})
        GRAPH_REL_TYPES = [row.get("relationshipType") for row in rows if row.get("relationshipType")]
        return GRAPH_REL_TYPES
    except Exception:
        return []


def _run_neo4j_query(query: str, params: Dict) -> List[Dict]:
    driver = _get_neo4j_driver()
    with driver.session() as session:
        result = session.run(query, params)
        return [record.data() for record in result]


def _normalize_int(value) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except Exception:
        return None


def _dataset_score(item: Dict, base_score: float) -> Tuple[float, List[str]]:
    score = float(base_score or 0.0)
    reasons: List[str] = []
    sample_count = _normalize_int(item.get("sample_count"))
    if sample_count:
        bonus = min(sample_count / 500.0, 1.0) * 0.3
        score += bonus
        reasons.append(f"sample_count_bonus={bonus:.2f}")
    citation_count = _normalize_int(item.get("citation_count")) or 0
    if citation_count:
        citation_bonus = min(citation_count / 50.0, 1.0) * 0.2
        score += citation_bonus
        reasons.append(f"citation_bonus={citation_bonus:.2f}")
    for field, bonus in (("summary", 0.08), ("organism", 0.04), ("platform", 0.04)):
        if item.get(field):
            score += bonus
            reasons.append(f"{field}_present={bonus:.2f}")
    return score, reasons


def _tokenize_query(text: str) -> List[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    stop = {"the", "and", "for", "with", "from", "that", "this", "into", "about", "data", "dataset"}
    return [tok for tok in tokens if tok not in stop and len(tok) > 2]


def _brain_intent(tokens: List[str]) -> bool:
    brain_terms = {
        "brain", "neuro", "cns", "cognitive", "memory", "alzheimer", "parkinson",
        "dementia", "hippocampus", "cortex", "frontal", "synaptic", "glia",
    }
    return any(token in brain_terms for token in tokens)


def _brain_match(item: Dict) -> bool:
    brain_terms = [
        "brain", "neuro", "cns", "cognitive", "memory", "alzheimer", "parkinson",
        "dementia", "hippocampus", "cortex", "frontal", "synaptic", "glia",
    ]
    concept_names = " ".join(
        [entry.get("name", "") for entry in item.get("concepts", []) if isinstance(entry, dict)]
    ).lower()
    text = " ".join(
        [
            str(item.get("title", "")),
            str(item.get("summary", "")),
            concept_names,
        ]
    ).lower()
    return any(term in text for term in brain_terms)


def _term_overlap(item: Dict, query: str) -> Tuple[float, List[str]]:
    tokens = _tokenize_query(query)
    if not tokens:
        return 0.0, []
    concept_names = " ".join(
        [entry.get("name", "") for entry in item.get("concepts", []) if isinstance(entry, dict)]
    )
    text = " ".join(
        [
            str(item.get("title", "")),
            str(item.get("summary", "")),
            str(item.get("organism", "")),
            str(item.get("platform", "")),
            concept_names,
        ]
    ).lower()
    hits = []
    for token in tokens:
        if token in text:
            hits.append(token)
    unique_hits = list(dict.fromkeys(hits))
    ratio = len(unique_hits) / len(tokens)
    return ratio, unique_hits[:4]


def _section_boost(item: Dict, query: str) -> Tuple[float, List[str]]:
    if os.getenv("PAPER_SECTION_BOOST", "true").lower() != "true":
        return 0.0, []
    tokens = _tokenize_query(query)
    if not tokens:
        return 0.0, []
    fields = [
        ("conclusion", 0.12),
        ("results", 0.08),
        ("abstract", 0.06),
        ("methods", 0.04),
    ]
    bonus = 0.0
    reasons = []
    for field, weight in fields:
        text = (item.get(field) or "").lower()
        if not text:
            continue
        hits = sum(1 for tok in tokens if tok in text)
        if hits:
            field_bonus = min(hits / max(len(tokens), 1), 1.0) * weight
            bonus += field_bonus
            reasons.append(f"{field}_match={field_bonus:.2f}")
    return bonus, reasons


def _graph_cache_get(key: str) -> Optional[Dict]:
    ttl = int(os.getenv("GRAPH_CACHE_TTL", "60"))
    entry = GRAPH_CACHE.get(key)
    if not entry:
        return None
    if (datetime.now().timestamp() - entry["ts"]) > ttl:
        GRAPH_CACHE.pop(key, None)
        return None
    return entry["payload"]


def _graph_cache_set(key: str, payload: Dict) -> None:
    GRAPH_CACHE[key] = {"ts": datetime.now().timestamp(), "payload": payload}


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    values_sorted = sorted(values)
    k = int(round((len(values_sorted) - 1) * pct))
    return values_sorted[min(max(k, 0), len(values_sorted) - 1)]


def _embed_query(text: str) -> Optional[List[float]]:
    if os.getenv("VECTOR_SEARCH_ENABLED", "false").lower() != "true":
        return None
    cache_key = f"embed:{text}"
    cached = _graph_cache_get(cache_key)
    if cached is not None:
        return cached
    base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    model = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
    try:
        with httpx.Client(timeout=30) as client:
            resp = client.post(
                f"{base_url}/api/embeddings",
                json={"model": model, "prompt": text},
            )
            resp.raise_for_status()
            data = resp.json()
            embedding = data.get("embedding")
            if isinstance(embedding, list):
                _graph_cache_set(cache_key, embedding)
                return embedding
    except Exception:
        return None
    return None


def graph_search_datasets(query: str, limit: int) -> List[Dict]:
    cache_key = f"datasets:{query}:{limit}"
    cached = _graph_cache_get(cache_key)
    if cached is not None:
        return cached
    rel_types = _get_relationship_types()
    with_concepts = "MENTIONS" in rel_types
    dataset_rows = []
    if with_concepts:
        dataset_rows = _run_neo4j_query(
            """
            CALL db.index.fulltext.queryNodes('dataset_fulltext', $q) YIELD node, score
            OPTIONAL MATCH (node)-[:MENTIONS]->(c:Concept)
            WITH node, score, collect(c)[0..8] AS concepts
            RETURN node{
                .*,
                citation_count: COUNT { (node)<-[:CITES_DATASET]-(:Paper) },
                concepts: [c IN concepts | c{.id, .name, .ontology}]
            } AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"q": query, "limit": limit},
        )
    else:
        dataset_rows = _run_neo4j_query(
            """
            CALL db.index.fulltext.queryNodes('dataset_fulltext', $q) YIELD node, score
            RETURN node{.*, citation_count: COUNT { (node)<-[:CITES_DATASET]-(:Paper) }} AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"q": query, "limit": limit},
        )

    concept_rows: List[Dict] = []
    if with_concepts:
        concept_rows = _run_neo4j_query(
            """
            CALL db.index.fulltext.queryNodes('concept_fulltext', $q) YIELD node, score
            MATCH (d:Dataset)-[:MENTIONS]->(node)
            WITH d, score, collect(node)[0..5] AS concepts
            RETURN d{
                .*,
                citation_count: COUNT { (d)<-[:CITES_DATASET]-(:Paper) },
                concepts: [c IN concepts | c{.id, .name, .ontology}]
            } AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"q": query, "limit": limit},
        )

    citation_rows: List[Dict] = []
    if "CITES_DATASET" in rel_types:
        citation_rows = _run_neo4j_query(
            """
            CALL db.index.fulltext.queryNodes($index, $q) YIELD node, score
            MATCH (node)-[:CITES_DATASET]->(d:Dataset)
            RETURN d{.*, citation_count: COUNT { (d)<-[:CITES_DATASET]-(:Paper) }} AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"q": query, "limit": limit, "index": os.getenv("PAPER_FT_INDEX", "paper_fulltext_v3")},
        )

    vector_rows: List[Dict] = []
    embedding = _embed_query(query)
    if embedding:
        vector_rows = _run_neo4j_query(
            """
            CALL db.index.vector.queryNodes('dataset_embedding', $k, $vector) YIELD node, score
            RETURN node{.*} AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"k": limit, "vector": embedding, "limit": limit},
        )

    combined: Dict[str, Dict] = {}
    all_rows = dataset_rows + concept_rows + citation_rows + vector_rows
    all_scores = [row.get("score", 0.0) for row in all_rows if row.get("score") is not None]
    max_score = max(all_scores) if all_scores else 1.0
    for row in all_rows:
        item = row.get("item", {})
        score = (row.get("score", 0.0) or 0.0) / max_score
        dataset_id = item.get("external_id") or item.get("id")
        if not dataset_id:
            continue
        existing = combined.get(dataset_id)
        if existing:
            existing["graph_score"] = max(existing.get("graph_score", 0.0), score)
            existing.setdefault("concepts", [])
            for concept in item.get("concepts", []):
                if concept not in existing["concepts"]:
                    existing["concepts"].append(concept)
        else:
            item["id"] = dataset_id
            item["graph_score"] = score
            combined[dataset_id] = item

    results = []
    strict_terms = os.getenv("GRAPH_STRICT_TERMS", "true").lower() == "true"
    min_term_hits = int(os.getenv("GRAPH_MIN_TERM_HITS", "1"))
    query_tokens = _tokenize_query(query)
    brain_intent = _brain_intent(query_tokens)
    for item in combined.values():
        term_ratio, term_hits = _term_overlap(item, query)
        if strict_terms and len(term_hits) < min_term_hits:
            continue
        if brain_intent and not _brain_match(item):
            continue
        final_score, reasons = _dataset_score(item, item.get("graph_score", 0.0))
        final_score = min(final_score + (term_ratio * 0.3), 1.0)
        if term_hits:
            reasons.append(f"query_terms={', '.join(term_hits)}")
        item["relevance"] = min(final_score, 1.0)
        item["rank_reasons"] = reasons
        results.append(item)
    results.sort(key=lambda row: row.get("relevance", 0.0), reverse=True)
    results = results[:limit]
    if os.getenv("DATASET_CITATIONS_ENABLED", "false").lower() == "true":
        citation_limit = int(os.getenv("DATASET_CITATIONS_LIMIT", "5"))
        pairs = [
            {"source": item.get("source"), "external_id": item.get("external_id")}
            for item in results
            if item.get("source") and item.get("external_id")
        ]
        if pairs:
            citation_rows = _run_neo4j_query(
                """
                UNWIND $pairs AS pair
                MATCH (d:Dataset {source: pair.source, external_id: pair.external_id})
                OPTIONAL MATCH (d)<-[:CITES_DATASET]-(p:Paper)
                WITH pair, p ORDER BY p.pub_date DESC
                WITH pair, collect(p{.pmid, .title, .pub_date})[0..$limit] AS papers
                RETURN pair AS key, papers
                """,
                {"pairs": pairs, "limit": citation_limit},
            )
            citations = {
                (row["key"]["source"], row["key"]["external_id"]): row.get("papers", [])
                for row in citation_rows
            }
            for item in results:
                key = (item.get("source"), item.get("external_id"))
                item["citing_papers"] = citations.get(key, [])
    _graph_cache_set(cache_key, results)
    return results


def graph_search_papers(query: str, limit: int) -> List[Dict]:
    cache_key = f"papers:{query}:{limit}"
    cached = _graph_cache_get(cache_key)
    if cached is not None:
        return cached
    rel_types = _get_relationship_types()
    with_concepts = "MENTIONS" in rel_types
    paper_index = os.getenv("PAPER_FT_INDEX", "paper_fulltext_v2")
    if with_concepts:
        rows = _run_neo4j_query(
            """
            CALL db.index.fulltext.queryNodes($index, $q) YIELD node, score
            OPTIONAL MATCH (node)-[:MENTIONS]->(c:Concept)
            WITH node, score, collect(c)[0..8] AS concepts
            RETURN node{
                .*,
                concepts: [c IN concepts | c{.id, .name, .ontology}]
            } AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"q": query, "limit": limit, "index": paper_index},
        )
    else:
        rows = _run_neo4j_query(
            """
            CALL db.index.fulltext.queryNodes($index, $q) YIELD node, score
            RETURN node{.*} AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"q": query, "limit": limit, "index": paper_index},
        )
    embedding = _embed_query(query)
    if embedding:
        vector_rows = _run_neo4j_query(
            """
            CALL db.index.vector.queryNodes('paper_embedding', $k, $vector) YIELD node, score
            RETURN node{.*} AS item, score
            ORDER BY score DESC
            LIMIT $limit
            """,
            {"k": limit, "vector": embedding, "limit": limit},
        )
        rows.extend(vector_rows)
    combined: Dict[str, Dict] = {}
    for row in rows:
        item = row.get("item", {})
        score = row.get("score", 0.0)
        pmid = item.get("pmid")
        if not pmid:
            continue
        existing = combined.get(pmid)
        if existing:
            existing["score"] = max(existing.get("score", 0.0), score)
            existing.setdefault("concepts", [])
            for concept in item.get("concepts", []):
                if concept not in existing["concepts"]:
                    existing["concepts"].append(concept)
        else:
            item["score"] = score
            combined[pmid] = item
    papers = list(combined.values())
    for item in papers:
        bonus, reasons = _section_boost(item, query)
        if bonus:
            item["score"] = item.get("score", 0.0) + bonus
            item.setdefault("rank_reasons", []).extend(reasons)
    papers.sort(key=lambda row: row.get("score", 0.0), reverse=True)
    papers = papers[:limit]
    _graph_cache_set(cache_key, papers)
    return papers

async def chembl_search_target(target_name: str) -> Optional[Dict]:
    url = "https://www.ebi.ac.uk/chembl/api/data/target/search"
    data = await _fetch_json(url, {"q": target_name, "format": "json"})
    targets = data.get("targets", [])
    return targets[0] if targets else None

async def chembl_target_activities(target_chembl_id: str, limit: int = 60) -> List[Dict]:
    url = "https://www.ebi.ac.uk/chembl/api/data/activity"
    data = await _fetch_json(url, {"target_chembl_id": target_chembl_id, "limit": limit, "format": "json"})
    return data.get("activities", [])

async def chembl_molecule_details(chembl_id: str) -> Dict:
    url = f"https://www.ebi.ac.uk/chembl/api/data/molecule/{chembl_id}"
    return await _fetch_json(url, {"format": "json"})

def _lipinski(smiles: Optional[str]) -> Tuple[Optional[bool], str]:
    if not smiles or not RDKit_AVAILABLE:
        return None, "Lipinski filter unavailable"
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return False, "Invalid SMILES"
    mw = Descriptors.MolWt(mol)
    logp = Descriptors.MolLogP(mol)
    hbd = Descriptors.NumHDonors(mol)
    hba = Descriptors.NumHAcceptors(mol)
    violations = []
    if mw > 500:
        violations.append(f"MW {mw:.1f} > 500")
    if logp > 5:
        violations.append(f"LogP {logp:.1f} > 5")
    if hbd > 5:
        violations.append(f"HBD {hbd} > 5")
    if hba > 10:
        violations.append(f"HBA {hba} > 10")
    if len(violations) <= 1:
        return True, "Drug-like (Lipinski)"
    return False, "; ".join(violations)

def _potency_score(activity: Dict) -> Tuple[float, str]:
    value = activity.get("standard_value")
    units = activity.get("standard_units")
    if value is None or units is None:
        return 0.0, "No potency reported"
    try:
        numeric = float(value)
    except Exception:
        return 0.0, "Invalid potency value"

    if units.lower() == "nm":
        nM = numeric
    elif units.lower() == "um":
        nM = numeric * 1000.0
    elif units.lower() == "pm":
        nM = numeric / 1000.0
    else:
        return 0.0, f"Potency in {units}"

    score = 1.0 / (nM + 1.0)
    return score, f"{numeric:g} {units}"

async def build_compound_candidates(target_name: str, target: Dict, activities: List[Dict], limit: int) -> Dict:
    target_id = target.get("target_chembl_id")
    target_label = target.get("pref_name") or target.get("organism") or target_name

    by_molecule: Dict[str, Dict] = {}
    for activity in activities:
        chembl_id = activity.get("molecule_chembl_id")
        if not chembl_id:
            continue
        entry = by_molecule.setdefault(
            chembl_id,
            {
                "chembl_id": chembl_id,
                "name": None,
                "smiles": activity.get("canonical_smiles"),
                "activities": [],
                "best_score": 0.0,
                "best_potency": None,
            },
        )
        entry["activities"].append(activity)
        score, potency_label = _potency_score(activity)
        if score > entry["best_score"]:
            entry["best_score"] = score
            entry["best_potency"] = potency_label

    semaphore = asyncio.Semaphore(6)

    async def enrich(entry: Dict) -> None:
        if entry.get("smiles") and entry.get("name"):
            return
        async with semaphore:
            detail = await chembl_molecule_details(entry["chembl_id"])
        structures = detail.get("molecule_structures") or {}
        entry["smiles"] = entry.get("smiles") or structures.get("canonical_smiles")
        entry["name"] = entry.get("name") or detail.get("pref_name") or detail.get("molecule_chembl_id")

    await asyncio.gather(*(enrich(entry) for entry in by_molecule.values()))

    enriched = []
    for entry in by_molecule.values():
        drug_like, lipinski_reason = _lipinski(entry.get("smiles"))
        score = entry.get("best_score", 0.0)
        if drug_like:
            score += 0.2
        if entry.get("smiles"):
            score += 0.05
        reasons = []
        if entry.get("best_potency"):
            reasons.append(f"Potency: {entry['best_potency']}")
        reasons.append(lipinski_reason)
        reasons.append("Source: ChEMBL target activities")
        enriched.append(
            {
                "name": entry.get("name") or entry["chembl_id"],
                "chembl_id": entry["chembl_id"],
                "smiles": entry.get("smiles"),
                "best_potency": entry.get("best_potency"),
                "score": round(score, 4),
                "drug_like": drug_like,
                "reasons": reasons,
            }
        )

    ranked = sorted(enriched, key=lambda item: item["score"], reverse=True)
    return {
        "target": {
            "query": target_name,
            "chembl_id": target_id,
            "label": target_label,
        },
        "candidates": ranked[:limit],
        "notes": ["Ranking uses ChEMBL potency where available.", "Lipinski filter applied when RDKit is installed."],
    }

async def assemble_compound_candidates(target_name: str, limit: int = 10) -> Dict:
    target = await chembl_search_target(target_name)
    if not target:
        return {
            "target": {"query": target_name},
            "candidates": [],
            "notes": ["No ChEMBL targets found for input."],
        }
    target_id = target.get("target_chembl_id")
    activities = await chembl_target_activities(target_id, limit=80)
    return await build_compound_candidates(target_name, target, activities, limit)

# ============================================================================
# GEO DATASET DISCOVERY (TRACK 2)
# ============================================================================

STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "about", "data",
    "dataset", "datasets", "study", "studies", "using", "analysis", "human", "mouse",
    "rats", "gene", "expression", "rna", "seq", "single", "cell", "cells", "omics",
    "disease", "patients", "controls", "cohort", "cohorts",
}

def _tokenize(text: str) -> List[str]:
    cleaned = "".join(ch.lower() if ch.isalnum() else " " for ch in text)
    tokens = [token for token in cleaned.split() if token and token not in STOPWORDS]
    return tokens

def _keyword_query(question: str) -> str:
    tokens = _tokenize(question)
    return " ".join(tokens[:8]) if tokens else question

def _safe_int(value: Optional[str]) -> int:
    try:
        return int(value)
    except Exception:
        return 0

def _apply_fielded_query(query: str, mode: str) -> str:
    cleaned = query.strip()
    if not cleaned:
        return cleaned
    field_map = {
        "title": "[Title]",
        "summary": "[Title/Abstract]",
        "conclusion": "[All Fields]",
        "author": "[Author]",
        "institution": "[Affiliation]",
    }
    suffix = field_map.get(mode, "[Title]")
    return f"{cleaned}{suffix}"

async def geo_search(query: str, max_results: int = 20, search_mode: str = "conclusion") -> List[Dict]:
    search_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    ncbi_key = os.getenv("NCBI_API_KEY", "").strip()
    ncbi_email = os.getenv("NCBI_EMAIL", "").strip()
    term = _apply_fielded_query(query, search_mode)
    params = {"db": "gds", "term": term, "retmax": max_results, "retmode": "json"}
    if ncbi_key:
        params["api_key"] = ncbi_key
    if ncbi_email:
        params["email"] = ncbi_email
    search_data = await _fetch_json(search_url, params)
    ids = search_data.get("esearchresult", {}).get("idlist", [])
    if not ids:
        return []

    datasets: List[Dict] = []
    summary_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"

    batch_size = 20
    for idx in range(0, len(ids), batch_size):
        batch = ids[idx:idx + batch_size]
        summary_params = {"db": "gds", "id": ",".join(batch), "retmode": "json"}
        if ncbi_key:
            summary_params["api_key"] = ncbi_key
        if ncbi_email:
            summary_params["email"] = ncbi_email
        summary_data = await _fetch_json(summary_url, summary_params)
        result_map = summary_data.get("result", {})
        for dataset_id in batch:
            info = result_map.get(dataset_id, {})
            accession = info.get("accession") or f"GDS{dataset_id}"
            title = info.get("title") or ""
            summary = info.get("summary") or ""
            organism = info.get("taxon") or ""
            platform = info.get("gpl") or ""
            sample_count = _safe_int(info.get("n_samples"))
            gse = info.get("gse") or ""
            pub_date = info.get("pdat") or info.get("rdat") or ""
            geo_url = f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={accession}"
            datasets.append(
                {
                    "id": accession,
                    "title": title,
                    "summary": summary,
                    "organism": organism,
                    "platform": platform,
                    "sample_count": sample_count,
                    "gse": gse,
                    "pub_date": pub_date,
                    "url": geo_url,
                    "source": "GEO",
                }
            )
        if idx + batch_size < len(ids):
            await asyncio.sleep(0.4)

    return datasets

def _score_dataset(dataset: Dict, query_tokens: List[str]) -> Tuple[float, List[str]]:
    title = (dataset.get("title") or "").lower()
    summary = (dataset.get("summary") or "").lower()
    sample_count = dataset.get("sample_count", 0)
    matches = [token for token in query_tokens if token in title or token in summary]
    text_score = min(len(matches) / max(len(query_tokens), 1), 1.0)
    sample_score = min(sample_count / 200.0, 1.0)
    meta_fields = ["summary", "organism", "platform", "pub_date"]
    meta_score = sum(1 for field in meta_fields if dataset.get(field)) / len(meta_fields)
    score = 0.55 * text_score + 0.25 * sample_score + 0.2 * meta_score

    reasons = []
    if matches:
        reasons.append(f"Matches query terms: {', '.join(matches[:4])}")
    if sample_count:
        reasons.append(f"{sample_count} samples")
    if dataset.get("organism"):
        reasons.append(f"Organism: {dataset['organism']}")
    if dataset.get("platform"):
        reasons.append(f"Platform: {dataset['platform']}")
    if dataset.get("pub_date"):
        reasons.append(f"Published: {dataset['pub_date']}")
    return score, reasons

def rank_datasets(datasets: List[Dict], question: str) -> List[Dict]:
    query_tokens = _tokenize(question)
    ranked = []
    for dataset in datasets:
        score, reasons = _score_dataset(dataset, query_tokens)
        dataset["relevance"] = round(score, 4)
        dataset["reasons"] = reasons
        sample_ratio = min((dataset.get("sample_count", 0) / 300.0), 1.0)
        dataset["quality_score"] = round(min(100.0, 100 * (0.6 * min(score, 1.0) + 0.4 * sample_ratio)), 1)
        ranked.append(dataset)
    return sorted(ranked, key=lambda item: item.get("relevance", 0), reverse=True)

def derive_topics(datasets: List[Dict], question: str) -> List[Dict]:
    tokens = _tokenize(question)
    topic_seed = tokens[:6]
    topic_map: Dict[str, List[str]] = {token: [] for token in topic_seed}
    for dataset in datasets:
        words = _tokenize(f"{dataset.get('title', '')} {dataset.get('summary', '')}")
        for token in topic_seed:
            if token in words:
                subtopics = [word for word in words if word not in topic_seed][:4]
                topic_map[token].extend(subtopics)
    topics = []
    for key, subs in topic_map.items():
        unique = []
        for sub in subs:
            if sub not in unique:
                unique.append(sub)
        topics.append({"name": key, "subtopics": unique[:5]})
    return topics[:6]

async def synthesize_summary(question: str, datasets: List[Dict]) -> str:
    if llm_backend == "dummy":
        if not datasets:
            return "No datasets found yet. Try refining the query."
        names = ", ".join([ds.get("id") or ds.get("title", "dataset") for ds in datasets[:3]])
        return f"Top datasets for '{question}' include {names}. Review sample sizes and metadata for fit."
    if not datasets:
        return "No datasets found yet. Try refining the query."
    prompt = "Summarize the top datasets for this research question in 3 bullet points.\n"
    prompt += "Use ONLY the datasets provided. Do not invent datasets or claims.\n"
    prompt += f"Question: {question}\n"
    prompt += "Datasets:\n"
    for dataset in datasets[:5]:
        prompt += f"- {dataset.get('id')} | {dataset.get('title')} | samples: {dataset.get('sample_count')}\n"
    response = await summary_llm.generate(prompt, max_tokens=200)
    cleaned = response.strip()
    if not cleaned:
        names = ", ".join([ds.get("id") or ds.get("title", "dataset") for ds in datasets[:3]])
        return f"Top datasets for '{question}' include {names}. Review sample sizes and metadata for fit."
    return cleaned

def _load_vault() -> List[Dict]:
    if not VAULT_PATH.exists():
        return []
    try:
        with VAULT_PATH.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return []

def _save_vault(items: List[Dict]) -> None:
    with VAULT_PATH.open("w", encoding="utf-8") as handle:
        json.dump(items, handle, indent=2)

def parse_geo_soft(text: str) -> Dict:
    series = {}
    platforms = []
    sample_ids = []
    sample_fields = set()
    characteristics = set()
    sample_preview = []
    current_sample = None
    current_fields = {}
    for line in text.splitlines():
        if line.startswith("^SAMPLE"):
            parts = line.split("=", 1)
            if len(parts) == 2:
                if current_sample:
                    sample_preview.append({"id": current_sample, **current_fields})
                current_sample = parts[1].strip()
                current_fields = {}
                sample_ids.append(parts[1].strip())
                if len(sample_preview) >= 20:
                    current_sample = None
                    break
        elif line.startswith("!Series_"):
            key, value = line.split("=", 1)
            series[key.replace("!Series_", "").strip()] = value.strip()
        elif line.startswith("!Series_platform_id"):
            _, value = line.split("=", 1)
            platforms.append(value.strip())
        elif current_sample and line.startswith("!Sample_title"):
            _, value = line.split("=", 1)
            current_fields["title"] = value.strip()
        elif current_sample and line.startswith("!Sample_source_name"):
            _, value = line.split("=", 1)
            current_fields["source"] = value.strip()
        elif current_sample and line.startswith("!Sample_organism_ch"):
            _, value = line.split("=", 1)
            current_fields["organism"] = value.strip()
        elif line.startswith("!Sample_characteristics_ch"):
            _, value = line.split("=", 1)
            value = value.strip()
            if ":" in value:
                key = value.split(":", 1)[0].strip()
                if key:
                    characteristics.add(key)
                    if current_sample:
                        current_fields[key] = value.split(":", 1)[1].strip()
            elif value:
                characteristics.add(value)
                if current_sample:
                    current_fields[value] = "present"
        elif line.startswith("!Sample_"):
            key = line.split("=", 1)[0].replace("!Sample_", "").strip()
            if key and not key.startswith("characteristics"):
                sample_fields.add(key)
    if current_sample:
        sample_preview.append({"id": current_sample, **current_fields})
    columns = sorted(sample_fields) + [f"characteristic:{item}" for item in sorted(characteristics)]
    return {
        "series": series,
        "platforms": sorted(set(platforms)),
        "sample_count": len(sample_ids),
        "sample_ids": sample_ids[:20],
        "sample_fields": sorted(sample_fields),
        "characteristics": sorted(characteristics),
        "sample_preview": sample_preview[:20],
        "columns": columns,
    }

async def geo_dataset_details(accession: str) -> Dict:
    acc = accession.strip()
    if not acc:
        return {"accession": accession, "columns": []}
    url = f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={acc}&targ=all&form=text&view=full"
    text = await _fetch_text(url)
    parsed = parse_geo_soft(text)
    if acc.startswith("GSE") and acc[3:].isdigit():
        prefix = f"GSE{acc[3:-3]}nnn"
        parsed["matrix_url"] = f"https://ftp.ncbi.nlm.nih.gov/geo/series/{prefix}/{acc}/matrix/"
        parsed["matrix_file_url"] = f"https://ftp.ncbi.nlm.nih.gov/geo/series/{prefix}/{acc}/matrix/{acc}_series_matrix.txt.gz"
        parsed["supplement_url"] = f"https://ftp.ncbi.nlm.nih.gov/geo/series/{prefix}/{acc}/suppl/"
    parsed["accession"] = acc
    parsed["source_url"] = f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={acc}"
    return parsed

# Register tools
async def search_datasets_func(query: str, max_results: int = 20, search_mode: str = "conclusion") -> List[Dict]:
    """Search graph-first using full-context Neo4j indexes."""
    graph_enabled = os.getenv("GRAPH_SEARCH_ENABLED", "true").lower() == "true"
    graph_required = os.getenv("GRAPH_REQUIRED", "true").lower() == "true"
    if graph_enabled and _neo4j_available():
        return await asyncio.to_thread(graph_search_datasets, query, max_results)
    if graph_required:
        raise RuntimeError("Neo4j graph search is required but unavailable.")
    go_url = os.getenv("GO_SEARCH_URL", "http://localhost:8081/search")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(go_url, params={"q": query, "max": max_results, "mode": search_mode})
            response.raise_for_status()
            data = response.json()
            results = data.get("results", [])
            if results:
                return results
    except Exception:
        pass
    return await geo_search(query, max_results=max_results, search_mode=search_mode)

async def rank_datasets_func(datasets: List[Dict], query: str) -> List[Dict]:
    """Rank datasets via Rust ranker (fallback to local ranking)."""
    if os.getenv("GRAPH_RANKER_ENABLED", "true").lower() == "true":
        has_graph_scores = any("graph_score" in item for item in datasets)
        if has_graph_scores:
            ranked = sorted(datasets, key=lambda item: item.get("relevance", 0.0), reverse=True)
            for item in ranked:
                if item.get("quality_score") is None:
                    sample_count = _normalize_int(item.get("sample_count")) or 0
                    quality = 100.0 * (
                        0.6 * min(item.get("relevance", 0.0), 1.0)
                        + 0.4 * min(sample_count / 300.0, 1.0)
                    )
                    item["quality_score"] = round(min(quality, 100.0), 1)
            return ranked
    # Removed Rust ranker fallback - using graph-based ranking only
    return rank_datasets(datasets, query)

tools_registry.register(
    "search_datasets",
    "Search for biomedical datasets",
    search_datasets_func,
    {"query": "string", "max_results": "integer"}
)

tools_registry.register(
    "rank_datasets",
    "Rank datasets by relevance",
    rank_datasets_func,
    {"datasets": "list", "query": "string"}
)

# ============================================================================
# AGENT EXECUTOR (YOUR CUSTOM IMPLEMENTATION)
# ============================================================================

class Agent:
    def __init__(self, name: str, role: str, llm: LLMInterface):
        self.name = name
        self.role = role
        self.llm = llm
        self.memory = []

    async def think(self, question: str, context: str = "") -> Dict:
        """Agent thinks about the problem"""
        prompt = f"""You are a {self.role} agent named {self.name}.

Question: {question}

Available tools:
- search_datasets: Search for biomedical datasets
- rank_datasets: Rank datasets by relevance

Respond with:
THOUGHT: Your reasoning
ACTION: tool_name
ACTION_INPUT: {{"param": "value"}}

Or if done:
THOUGHT: Final conclusion
ACTION: DONE
ACTION_INPUT: {{"result": "your answer"}}
"""
        response = await self.llm.generate(prompt)
        
        # Parse response (simplified)
        lines = response.split('\n')
        thought = ""
        action = "DONE"
        action_input = {}
        
        for line in lines:
            if line.startswith("THOUGHT:"):
                thought = line.replace("THOUGHT:", "").strip()
            elif line.startswith("ACTION:"):
                action = line.replace("ACTION:", "").strip()
            elif line.startswith("ACTION_INPUT:"):
                try:
                    action_input = json.loads(line.replace("ACTION_INPUT:", "").strip())
                except:
                    action_input = {}
        
        return {
            "thought": thought,
            "action": action,
            "action_input": action_input,
            "raw_response": response
        }

# ============================================================================
# ORCHESTRATOR (YOUR CUSTOM IMPLEMENTATION)
# ============================================================================

class Orchestrator:
    def __init__(self, llm: LLMInterface, tools: ToolRegistry):
        self.llm = llm
        self.tools = tools
        self.agents = {}
        self.execution_history = []

    def create_agent(self, name: str, role: str) -> Agent:
        agent = Agent(name, role, self.llm)
        self.agents[name] = agent
        return agent

    async def execute_workflow(self, question: str, agent_names: List[str], search_mode: str = "title") -> Dict:
        """Execute a deterministic dataset discovery workflow"""
        execution = {
            "id": str(uuid.uuid4()),
            "question": question,
            "status": "running",
            "steps": [],
            "agents": agent_names,
            "start_time": datetime.now().isoformat(),
        }

        try:
            query_plan = _keyword_query(question)
            execution["steps"].append({
                "agent": "PlannerAgent",
                "thought": "Preserve full context and extract backup keywords.",
                "action": "derive_query",
                "observation": {"query": query_plan},
                "timestamp": datetime.now().isoformat(),
            })

            datasets = await search_datasets_func(question, max_results=20, search_mode=search_mode)
            execution["steps"].append({
                "agent": "SearchAgent",
                "thought": "Graph-first search over full-context query.",
                "action": "search_datasets",
                "observation": {"query": question, "mode": search_mode, "datasets": datasets},
                "timestamp": datetime.now().isoformat(),
            })

            if not datasets and query_plan:
                datasets = await search_datasets_func(query_plan, max_results=20, search_mode=search_mode)
                execution["steps"].append({
                    "agent": "SearchAgent",
                    "thought": "Fallback to compact keyword query for recall.",
                    "action": "search_datasets_fallback",
                    "observation": {"query": query_plan, "mode": search_mode, "datasets": datasets},
                    "timestamp": datetime.now().isoformat(),
                })

            ranked = await rank_datasets_func(datasets, question)
            filtered = [item for item in ranked if item.get("relevance", 0) >= 0.2]
            top_ranked = filtered[:10]
            if not top_ranked:
                execution["notes"] = [
                    "No strict relevance matches found. Try broader search scope or adjust the query."
                ]
            execution["steps"].append({
                "agent": "RankingAgent",
                "thought": "Score relevance and dataset quality signals.",
                "action": "rank_datasets",
                "observation": {"datasets": top_ranked},
                "timestamp": datetime.now().isoformat(),
            })

            topics = derive_topics(top_ranked, question)
            summary = await synthesize_summary(question, top_ranked)
            execution["steps"].append({
                "agent": "SynthesisAgent",
                "thought": "Summarize findings and highlight next actions.",
                "action": "summarize",
                "observation": summary,
                "timestamp": datetime.now().isoformat(),
            })

            execution["datasets"] = top_ranked
            execution["topics"] = topics
            execution["summary"] = summary
            execution["status"] = "success"
        except Exception as e:
            execution["status"] = "error"
            execution["error"] = str(e)

        execution["end_time"] = datetime.now().isoformat()
        self.execution_history.append(execution)
        return execution

# Initialize orchestrator
orchestrator = Orchestrator(llm, tools_registry)

# Create agents
orchestrator.create_agent("SearchAgent", "biomedical dataset search specialist")
orchestrator.create_agent("RankingAgent", "relevance evaluation specialist")
orchestrator.create_agent("SynthesisAgent", "findings synthesis specialist")

# ============================================================================
# API ENDPOINTS
# ============================================================================

class WorkflowRequest(BaseModel):
    question: str
    search_mode: str = "conclusion"
    agents: List[str] = ["SearchAgent", "RankingAgent", "SynthesisAgent"]

class GraphSearchRequest(BaseModel):
    query: str
    limit: int = 50
    include_papers: bool = True
    include_datasets: bool = True

class LiteratureMetaRequest(BaseModel):
    query: str
    limit: int = 1000
    summary_limit: int = 20

class DiscoveryRequest(BaseModel):
    hypothesis: str
    dataset_limit: int = 50
    paper_limit: int = 1000
    summary_limit: int = 20

class CompoundRequest(BaseModel):
    target: str
    max_results: int = 10
    input_format: str = "protein_name"

class VaultSaveRequest(BaseModel):
    question: str
    datasets: List[Dict]
    tags: List[str] = []

@app.post("/workflow/execute")
async def execute_workflow(req: WorkflowRequest):
    """Execute a multi-agent workflow"""
    result = await orchestrator.execute_workflow(req.question, req.agents, req.search_mode)
    return result


def _consensus_label(text: str) -> str:
    if not text:
        return "inconclusive"
    text_lower = text.lower()
    support_terms = ["increase", "promote", "activate", "upregulate", "enhance", "associated with", "correlated with"]
    refute_terms = ["decrease", "inhibit", "suppress", "downregulate", "reduce", "not associated", "no association"]
    support = any(term in text_lower for term in support_terms)
    refute = any(term in text_lower for term in refute_terms)
    if support and not refute:
        return "support"
    if refute and not support:
        return "refute"
    return "inconclusive"


def _extract_year(pub_date: Optional[str]) -> Optional[int]:
    if not pub_date:
        return None
    match = re.search(r"\b(19|20)\d{2}\b", pub_date)
    if match:
        return int(match.group(0))
    return None


def _influence_score(score: float, pub_date: Optional[str]) -> float:
    year = _extract_year(pub_date)
    if not year:
        return float(score or 0.0)
    current_year = int(os.getenv("CURRENT_YEAR", str(datetime.now().year)))
    recency = max(0.0, min(1.0, (year - (current_year - 10)) / 10.0))
    return float(score or 0.0) * 0.7 + recency * 0.3


def _derive_topics(papers: List[Dict], max_topics: int = 6) -> List[Dict]:
    counts: Dict[str, int] = {}
    for paper in papers:
        for concept in paper.get("concepts", []):
            key = f"{concept.get('ontology')}:{concept.get('name')}"
            counts[key] = counts.get(key, 0) + 1
    if counts:
        ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)[:max_topics]
        return [{"topic": key, "count": count} for key, count in ranked]
    keywords: Dict[str, int] = {}
    for paper in papers:
        title = (paper.get("title") or "").lower()
        for token in _tokenize_query(title):
            keywords[token] = keywords.get(token, 0) + 1
    ranked = sorted(keywords.items(), key=lambda item: item[1], reverse=True)[:max_topics]
    return [{"topic": key, "count": count} for key, count in ranked]


@app.post("/graph/search")
async def graph_search(req: GraphSearchRequest):
    if not _neo4j_available():
        raise HTTPException(status_code=503, detail="Neo4j unavailable")
    payload: Dict[str, List[Dict]] = {}
    if req.include_datasets:
        payload["datasets"] = await asyncio.to_thread(graph_search_datasets, req.query, req.limit)
    if req.include_papers:
        payload["papers"] = await asyncio.to_thread(graph_search_papers, req.query, req.limit)
    payload["query"] = req.query
    return payload


@app.post("/literature/meta")
async def literature_meta(req: LiteratureMetaRequest):
    if not _neo4j_available():
        raise HTTPException(status_code=503, detail="Neo4j unavailable")
    limit = min(req.limit, 1000)
    papers = await asyncio.to_thread(graph_search_papers, req.query, limit)
    consensus_counts = {"support": 0, "refute": 0, "inconclusive": 0}
    for paper in papers:
        label = _consensus_label(f"{paper.get('title', '')} {paper.get('summary', '')}")
        consensus_counts[label] += 1
        paper["consensus_label"] = label
        paper["influence_score"] = _influence_score(paper.get("score", 0.0), paper.get("pub_date"))

    ranked = sorted(papers, key=lambda p: p.get("influence_score", 0.0), reverse=True)
    topics = _derive_topics(ranked[: min(200, len(ranked))])
    top_for_summary = ranked[: max(1, min(req.summary_limit, 50))]
    prompt = "Summarize the current consensus and key findings in 5 bullets.\n"
    for paper in top_for_summary:
        title = paper.get("title") or ""
        summary = paper.get("summary") or ""
        prompt += f"- {title}: {summary}\n"
    summary = ""
    summary_error = None
    try:
        summary = await summary_llm.generate(prompt, max_tokens=400)
    except Exception as exc:
        summary_error = str(exc)

    return {
        "query": req.query,
        "total": len(papers),
        "consensus": {
            "support": consensus_counts["support"],
            "refute": consensus_counts["refute"],
            "inconclusive": consensus_counts["inconclusive"],
            "method": "keyword_polarity",
        },
        "influence_method": {
            "citation_count": "not_available_open_access",
            "recency": "linear_last_10y",
            "text_relevance": "neo4j_fulltext",
        },
        "top_papers": ranked[: min(100, len(ranked))],
        "topics": topics,
        "summary": summary,
        "summary_error": summary_error,
    }


@app.post("/discovery/execute")
async def discovery_execute(req: DiscoveryRequest):
    if not _neo4j_available():
        raise HTTPException(status_code=503, detail="Neo4j unavailable")
    datasets = await asyncio.to_thread(graph_search_datasets, req.hypothesis, req.dataset_limit)
    ranked_datasets = await rank_datasets_func(datasets, req.hypothesis)
    meta = await literature_meta(
        LiteratureMetaRequest(
            query=req.hypothesis,
            limit=req.paper_limit,
            summary_limit=req.summary_limit,
        )
    )
    return {
        "hypothesis": req.hypothesis,
        "datasets": ranked_datasets[: req.dataset_limit],
        "literature": meta,
        "topics": meta.get("topics", []),
    }

@app.post("/compound/predict")
async def predict_compounds(req: CompoundRequest):
    """Predict compound candidates for a target using a chained workflow."""
    steps = []
    target = await chembl_search_target(req.target)
    steps.append(
        {
            "agent": "TargetAgent",
            "action": "resolve_target",
            "observation": target.get("target_chembl_id") if target else None,
            "timestamp": datetime.now().isoformat(),
        }
    )

    if not target:
        return {
            "id": str(uuid.uuid4()),
            "status": "no_data",
            "target": {"query": req.target, "input_format": req.input_format},
            "steps": steps,
            "candidates": [],
            "notes": ["No ChEMBL targets found for input."],
        }

    activities = await chembl_target_activities(target.get("target_chembl_id"), limit=80)
    steps.append(
        {
            "agent": "SearchAgent",
            "action": "fetch_chembl_activities",
            "observation": {"activity_count": len(activities)},
            "timestamp": datetime.now().isoformat(),
        }
    )

    result = await build_compound_candidates(req.target, target, activities, req.max_results)
    drug_like_count = len([c for c in result["candidates"] if c.get("drug_like")])
    steps.append(
        {
            "agent": "RankingAgent",
            "action": "rank_and_filter",
            "observation": {
                "candidate_count": len(result["candidates"]),
                "drug_like": drug_like_count,
            },
            "timestamp": datetime.now().isoformat(),
        }
    )

    return {
        "id": str(uuid.uuid4()),
        "status": "success",
        "target": {**result["target"], "input_format": req.input_format},
        "steps": steps,
        "candidates": result["candidates"],
        "notes": result["notes"],
    }

@app.post("/vault/save")
async def save_to_vault(req: VaultSaveRequest):
    if not req.datasets:
        raise HTTPException(status_code=400, detail="No datasets provided")
    vault = _load_vault()
    entry = {
        "id": str(uuid.uuid4()),
        "question": req.question,
        "datasets": req.datasets,
        "tags": req.tags,
        "created_at": datetime.now().isoformat(),
    }
    vault.append(entry)
    _save_vault(vault)
    return {"status": "saved", "entry": entry, "count": len(vault)}

@app.get("/vault/list")
async def list_vault():
    return {"status": "ok", "items": _load_vault()}

@app.delete("/vault/delete/{entry_id}")
async def delete_vault_entry(entry_id: str):
    vault = _load_vault()
    original_length = len(vault)
    vault = [entry for entry in vault if entry.get("id") != entry_id]

    if len(vault) == original_length:
        raise HTTPException(status_code=404, detail="Vault entry not found")

    _save_vault(vault)
    return {"status": "ok", "message": "Vault entry deleted", "id": entry_id}

@app.get("/dataset/details")
async def dataset_details(accession: str):
    details = await geo_dataset_details(accession)
    return {"status": "ok", "details": details}

@app.get("/health")
async def health():
    """Health check"""
    return {
        "status": "healthy" if _neo4j_available() else "degraded",
        "service": "ai-orchestrator",
        "port": 8084,
        "agents": list(orchestrator.agents.keys()),
        "neo4j": "ok" if _neo4j_available() else "unavailable",
        "ollama": "ok" if _http_available(f"{os.getenv('OLLAMA_BASE_URL', 'http://localhost:11434')}/api/tags") else "unavailable",
    }


@app.get("/metrics/latency")
async def latency_metrics():
    payload = {}
    for path, values in METRICS.items():
        values_list = list(values)
        payload[path] = {
            "count": len(values_list),
            "p50_ms": _percentile(values_list, 0.5),
            "p95_ms": _percentile(values_list, 0.95),
            "p99_ms": _percentile(values_list, 0.99),
        }
    return {"metrics": payload}

if __name__ == "__main__":
    import uvicorn
    _preflight_orchestrator()
    uvicorn.run(app, host="0.0.0.0", port=8084)
