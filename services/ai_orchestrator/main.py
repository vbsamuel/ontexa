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

load_dotenv()

app = FastAPI(title="ONTEXA Orchestrator", version="2.0")

CACHE_DIR = Path(__file__).resolve().parent / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
VAULT_PATH = Path(__file__).resolve().parent / "vault.json"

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
        async with httpx.AsyncClient() as client:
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

class DummyLLM(LLMInterface):
    """Dummy LLM for testing without model"""
    async def generate(self, prompt: str, max_tokens: int = 2000) -> str:
        return "This is a dummy response. Replace with real LLM."

# Initialize LLM
llm_backend = os.getenv("LLM_BACKEND", "dummy")
if llm_backend == "ollama":
    ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model = os.getenv("LLM_MODEL", "granite3.2-vision:2b")
    summary_model = os.getenv("LLM_SUMMARY_MODEL", "").strip()
    llm = OllamaLLM(base_url=ollama_base_url, model=ollama_model)
    summary_llm = OllamaLLM(base_url=ollama_base_url, model=summary_model) if summary_model else llm
else:
    llm = DummyLLM()
    summary_llm = llm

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

def _cache_key(prefix: str, payload: Dict) -> Path:
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    return CACHE_DIR / f"{prefix}_{digest}.json"

def _cache_get(path: Path) -> Optional[Dict]:
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except Exception:
            return None
    return None

def _cache_set(path: Path, payload: Dict) -> None:
    try:
        with path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle)
    except Exception:
        return None

async def _fetch_json(url: str, params: Optional[Dict] = None, retries: int = 2) -> Dict:
    cache_path = _cache_key("http", {"url": url, "params": params or {}})
    cached = _cache_get(cache_path)
    if cached is not None:
        return cached
    attempt = 0
    while True:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(url, params=params)
        if response.status_code != 429 or attempt >= retries:
            response.raise_for_status()
            data = response.json()
            _cache_set(cache_path, data)
            return data
        await asyncio.sleep(0.6 * (attempt + 1))
        attempt += 1

async def _fetch_text(url: str, retries: int = 2) -> str:
    cache_path = _cache_key("text", {"url": url})
    cached = _cache_get(cache_path)
    if cached is not None and isinstance(cached, dict) and "text" in cached:
        return cached["text"]
    attempt = 0
    while True:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(url)
        if response.status_code != 429 or attempt >= retries:
            response.raise_for_status()
            text = response.text
            _cache_set(cache_path, {"text": text})
            return text
        await asyncio.sleep(0.6 * (attempt + 1))
        attempt += 1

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
        dataset["quality_score"] = round(100 * (0.6 * score + 0.4 * (dataset.get("sample_count", 0) / 300.0)), 1)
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
    """Search GEO via Go ingest service (fallback to direct GEO)."""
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
    ranker_url = os.getenv("RANKER_URL", "http://localhost:8082/rank")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(ranker_url, json={"datasets": datasets, "query": query})
            response.raise_for_status()
            data = response.json()
            ranked = data.get("ranked", [])
            if ranked:
                return ranked
    except Exception:
        pass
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
                "thought": "Derive compact search query from user question.",
                "action": "derive_query",
                "observation": {"query": query_plan},
                "timestamp": datetime.now().isoformat(),
            })

            datasets = await search_datasets_func(query_plan, max_results=20, search_mode=search_mode)
            if not datasets:
                datasets = await search_datasets_func(question, max_results=20, search_mode=search_mode)
                execution["steps"].append({
                    "agent": "SearchAgent",
                    "thought": "Fallback to full question search for broader recall.",
                    "action": "search_datasets_fallback",
                    "observation": {"query": question, "mode": search_mode, "datasets": datasets},
                    "timestamp": datetime.now().isoformat(),
                })
            else:
                execution["steps"].append({
                    "agent": "SearchAgent",
                    "thought": "Search public repositories for candidate datasets.",
                    "action": "search_datasets",
                    "observation": {"query": query_plan, "mode": search_mode, "datasets": datasets},
                    "timestamp": datetime.now().isoformat(),
                })

            if not datasets:
                tokens = _tokenize(question)
                if tokens:
                    datasets = await search_datasets_func(tokens[0], max_results=20, search_mode=search_mode)
                    execution["steps"].append({
                        "agent": "SearchAgent",
                        "thought": "Fallback to core keyword to recover sparse results.",
                        "action": "search_datasets_keyword",
                        "observation": {"query": tokens[0], "mode": search_mode, "datasets": datasets},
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
        "status": "healthy",
        "service": "ai-orchestrator",
        "port": 8084,
        "llm_backend": llm_backend,
        "agents": list(orchestrator.agents.keys()),
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8084)
