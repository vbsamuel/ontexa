import argparse
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import requests
from neo4j import GraphDatabase

from ontology import OntologyMatcher, load_ontology_matcher


NCBI_BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
DEFAULT_BATCH_SIZE = 100


def _ncbi_params() -> Dict[str, str]:
    params: Dict[str, str] = {"retmode": "json"}
    api_key = os.getenv("NCBI_API_KEY")
    email = os.getenv("NCBI_EMAIL")
    if api_key:
        params["api_key"] = api_key
    if email:
        params["email"] = email
    return params


def ncbi_esearch(db: str, term: str, retmax: int, date_range: Optional[Tuple[str, str]]) -> List[str]:
    params = _ncbi_params()
    params.update({"db": db, "term": term, "retmax": str(retmax)})
    if date_range:
        params.update({"datetype": "pdat", "mindate": date_range[0], "maxdate": date_range[1]})
    resp = requests.get(f"{NCBI_BASE_URL}/esearch.fcgi", params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    return data.get("esearchresult", {}).get("idlist", [])


def ncbi_esummary(db: str, ids: List[str]) -> Dict[str, dict]:
    if not ids:
        return {}
    params = _ncbi_params()
    params.update({"db": db, "id": ",".join(ids)})
    resp = requests.get(f"{NCBI_BASE_URL}/esummary.fcgi", params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    return data.get("result", {})


def ncbi_efetch_pubmed(ids: List[str]) -> Dict[str, Dict[str, Optional[str]]]:
    if not ids:
        return {}
    params = _ncbi_params()
    params.update({"db": "pubmed", "id": ",".join(ids), "retmode": "xml"})
    resp = requests.get(f"{NCBI_BASE_URL}/efetch.fcgi", params=params, timeout=30)
    resp.raise_for_status()
    root = ET.fromstring(resp.text)
    results: Dict[str, Dict[str, Optional[str]]] = {}
    for article in root.findall(".//{*}PubmedArticle"):
        pmid_el = article.find(".//{*}PMID")
        pmid = pmid_el.text.strip() if pmid_el is not None and pmid_el.text else None
        if not pmid:
            continue
        abstract_texts = []
        conclusion_texts = []
        for abst in article.findall(".//{*}AbstractText"):
            label = (abst.attrib.get("Label") or abst.attrib.get("NlmCategory") or "").upper()
            text = "".join(abst.itertext()).strip()
            if not text:
                continue
            abstract_texts.append(text)
            if "CONCLUSION" in label:
                conclusion_texts.append(text)
        abstract = " ".join(abstract_texts).strip() if abstract_texts else None
        conclusion = " ".join(conclusion_texts).strip() if conclusion_texts else None
        results[pmid] = {"abstract": abstract, "conclusion": conclusion}
    return results


def ncbi_elink_pubmed_to_pmc(ids: List[str]) -> Dict[str, List[str]]:
    if not ids:
        return {}
    params = _ncbi_params()
    params.update({"dbfrom": "pubmed", "db": "pmc", "id": ",".join(ids), "retmode": "json"})
    resp = requests.get(f"{NCBI_BASE_URL}/elink.fcgi", params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    results: Dict[str, List[str]] = {}
    for linkset in data.get("linksets", []):
        pmid = None
        ids_block = linkset.get("ids", [])
        if ids_block:
            pmid = ids_block[0]
        if not pmid:
            continue
        pmc_ids = []
        for linksetdb in linkset.get("linksetdbs", []):
            pmc_ids.extend([f"PMC{pid}" for pid in linksetdb.get("links", [])])
        if pmc_ids:
            results[pmid] = pmc_ids
    return results


def ncbi_efetch_pmc(pmc_id: str) -> Optional[str]:
    params = _ncbi_params()
    params.update({"db": "pmc", "id": pmc_id, "retmode": "xml"})
    resp = requests.get(f"{NCBI_BASE_URL}/efetch.fcgi", params=params, timeout=30)
    resp.raise_for_status()
    return resp.text


def _extract_pmc_sections(xml_text: str) -> Dict[str, Optional[str]]:
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return {}
    body = root.find(".//{*}body")
    if body is None:
        return {}
    full_text = " ".join(body.itertext()).strip()
    sections = {
        "methods": [],
        "results": [],
        "discussion": [],
        "conclusion": [],
    }
    for sec in body.findall(".//{*}sec"):
        title = (sec.findtext("{*}title") or "").lower()
        text = " ".join(sec.itertext()).strip()
        if not text:
            continue
        if "method" in title or "materials" in title:
            sections["methods"].append(text)
        elif "result" in title:
            sections["results"].append(text)
        elif "discussion" in title:
            sections["discussion"].append(text)
        elif "conclusion" in title:
            sections["conclusion"].append(text)
    return {
        "full_text": full_text or None,
        "methods": " ".join(sections["methods"]).strip() or None,
        "results": " ".join(sections["results"]).strip() or None,
        "discussion": " ".join(sections["discussion"]).strip() or None,
        "conclusion_full": " ".join(sections["conclusion"]).strip() or None,
    }


def _embeddings_enabled() -> bool:
    return os.getenv("EMBEDDINGS_ENABLED", "false").lower() == "true"


# Import BioBERT embeddings module
try:
    from embeddings import embed_text, embed_texts_batch, get_embedder
    BIOBERT_AVAILABLE = True
except ImportError:
    BIOBERT_AVAILABLE = False
    print("Warning: BioBERT embeddings not available. Install transformers, torch, sentence-transformers.")

    def embed_text(text: str) -> Optional[List[float]]:
        """Fallback: no embeddings available"""
        return None


def _build_embedding_from_parts(parts: List[Optional[str]]) -> Optional[List[float]]:
    """Build embedding from text parts using BioBERT"""
    if not _embeddings_enabled():
        return None

    text = " ".join([part for part in parts if part])
    if not text:
        return None

    max_chars = int(os.getenv("EMBEDDING_MAX_CHARS", "4000"))
    if len(text) > max_chars:
        text = text[:max_chars]

    return embed_text(text)


def ingest_pubmed(
    session,
    matcher: Optional[OntologyMatcher],
    term: str,
    limit: int,
    date_range: Optional[Tuple[str, str]],
) -> int:
    ids = ncbi_esearch("pubmed", term, limit, date_range)
    summaries = ncbi_esummary("pubmed", ids)
    abstract_map = {}
    if os.getenv("PUBMED_EFETCH_ENABLED", "true").lower() == "true":
        try:
            abstract_map = ncbi_efetch_pubmed(ids)
        except Exception:
            abstract_map = {}
    pmc_map: Dict[str, List[str]] = {}
    pmc_sections: Dict[str, Dict[str, Optional[str]]] = {}
    if os.getenv("PMC_EFETCH_ENABLED", "false").lower() == "true":
        try:
            pmc_map = ncbi_elink_pubmed_to_pmc(ids)
            pmc_limit = int(os.getenv("PMC_EFETCH_LIMIT", "20"))
            fetched = 0
            for pmid, pmc_ids in pmc_map.items():
                if fetched >= pmc_limit:
                    break
                if not pmc_ids:
                    continue
                xml_text = ncbi_efetch_pmc(pmc_ids[0])
                if not xml_text:
                    continue
                pmc_sections[pmid] = _extract_pmc_sections(xml_text)
                fetched += 1
        except Exception:
            pmc_map = {}
    count = 0
    rows: List[dict] = []
    for pmid in ids:
        item = summaries.get(pmid, {})
        if not item:
            continue
        authors = [a.get("name") for a in item.get("authors", []) if a.get("name")]
        title = item.get("title")
        summary = item.get("summary")
        abstract = abstract_map.get(pmid, {}).get("abstract")
        conclusion = abstract_map.get(pmid, {}).get("conclusion")
        pmc = pmc_sections.get(pmid, {})
        full_text = pmc.get("full_text")
        methods = pmc.get("methods")
        results = pmc.get("results")
        discussion = pmc.get("discussion")
        conclusion_full = pmc.get("conclusion_full")
        if not conclusion and conclusion_full:
            conclusion = conclusion_full
        text_for_match = " ".join([part for part in [summary, abstract, conclusion] if part])
        if full_text:
            text_for_match = " ".join([text_for_match, _truncate_text(full_text)])
        mentions = _build_mentions(matcher, title, text_for_match)
        embedding = _build_embedding_from_parts([title, summary, abstract, conclusion, methods, results, discussion])
        dataset_refs = _extract_dataset_refs(
            " ".join([part for part in [title, summary, abstract, conclusion, full_text] if part])
        )
        rows.append(
            {
                "pmid": pmid,
                "title": title,
                "journal": item.get("fulljournalname"),
                "pub_date": item.get("pubdate"),
                "summary": summary,
                "abstract": abstract,
                "conclusion": conclusion,
                "full_text": full_text,
                "methods": methods,
                "results": results,
                "discussion": discussion,
                "authors": authors,
                "mentions": mentions,
                "dataset_refs": dataset_refs,
                "embedding": embedding,
                "embedding_model": os.getenv("EMBEDDING_MODEL", "nomic-embed-text"),
            }
        )
        if len(rows) >= DEFAULT_BATCH_SIZE:
            session.execute_write(_upsert_papers_batch, rows=rows)
            count += len(rows)
            rows = []
    if rows:
        session.execute_write(_upsert_papers_batch, rows=rows)
        count += len(rows)
    return count


def ingest_geo(
    session,
    matcher: Optional[OntologyMatcher],
    term: str,
    limit: int,
    date_range: Optional[Tuple[str, str]],
) -> int:
    ids = ncbi_esearch("gds", term, limit, date_range)
    summaries = ncbi_esummary("gds", ids)
    count = 0
    rows: List[dict] = []
    for uid in ids:
        item = summaries.get(uid, {})
        if not item:
            continue
        accession = item.get("accession") or f"GDS{uid}"
        title = item.get("title")
        summary = item.get("summary")
        pub_date = item.get("pdat") or item.get("rdat")
        mentions = _build_mentions(matcher, title, summary)
        embedding = _build_embedding_from_parts([title, summary])
        rows.append(
            {
                "source": "GEO",
                "external_id": accession,
                "title": title,
                "summary": summary,
                "organism": item.get("taxon"),
                "sample_count": item.get("n_samples"),
                "platform": item.get("gpl"),
                "gse": item.get("gse"),
                "pub_date": pub_date,
                "url": f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={accession}",
                "raw_json": json.dumps(item),
                "mentions": mentions,
                "embedding": embedding,
                "embedding_model": os.getenv("EMBEDDING_MODEL", "nomic-embed-text"),
            }
        )
        if len(rows) >= DEFAULT_BATCH_SIZE:
            session.execute_write(_upsert_datasets_batch, rows=rows)
            count += len(rows)
            rows = []
    if rows:
        session.execute_write(_upsert_datasets_batch, rows=rows)
        count += len(rows)
    return count


def ingest_sra(
    session,
    matcher: Optional[OntologyMatcher],
    term: str,
    limit: int,
    date_range: Optional[Tuple[str, str]],
) -> int:
    ids = ncbi_esearch("sra", term, limit, date_range)
    summaries = ncbi_esummary("sra", ids)
    count = 0
    rows: List[dict] = []
    for uid in ids:
        item = summaries.get(uid, {})
        if not item:
            continue
        accession = item.get("accession") or item.get("uid") or uid
        title = item.get("title") or item.get("study_title")
        summary = item.get("summary") or item.get("study_abstract")
        mentions = _build_mentions(matcher, title, summary)
        embedding = _build_embedding_from_parts([title, summary])
        rows.append(
            {
                "source": "SRA",
                "external_id": accession,
                "title": title,
                "summary": summary,
                "organism": item.get("organism"),
                "sample_count": item.get("sample_count"),
                "platform": item.get("platform"),
                "gse": item.get("gse"),
                "pub_date": item.get("published"),
                "url": item.get("url"),
                "raw_json": json.dumps(item),
                "mentions": mentions,
                "embedding": embedding,
                "embedding_model": os.getenv("EMBEDDING_MODEL", "nomic-embed-text"),
            }
        )
        if len(rows) >= DEFAULT_BATCH_SIZE:
            session.execute_write(_upsert_datasets_batch, rows=rows)
            count += len(rows)
            rows = []
    if rows:
        session.execute_write(_upsert_datasets_batch, rows=rows)
        count += len(rows)
    return count


def _upsert_papers_batch(tx, rows: List[dict]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (p:Paper {pmid: row.pmid})
        SET p.title = row.title,
            p.journal = row.journal,
            p.pub_date = row.pub_date,
            p.summary = row.summary,
            p.abstract = row.abstract,
            p.conclusion = row.conclusion,
            p.full_text = coalesce(row.full_text, p.full_text),
            p.methods = coalesce(row.methods, p.methods),
            p.results = coalesce(row.results, p.results),
            p.discussion = coalesce(row.discussion, p.discussion),
            p.source = "PubMed",
            p.embedding = coalesce(row.embedding, p.embedding),
            p.embedding_model = coalesce(row.embedding_model, p.embedding_model),
            p.updated_at = timestamp()
        FOREACH (author_name IN row.authors |
            MERGE (a:Author {name: author_name})
            MERGE (a)-[:AUTHORED]->(p)
        )
        FOREACH (mention IN row.mentions |
            MERGE (c:Concept {id: mention.id})
            SET c.name = mention.name,
                c.ontology = mention.ontology
            MERGE (p)-[r:MENTIONS]->(c)
            SET r.matched_terms = mention.matched_terms,
                r.fields = mention.fields,
                r.confidence = mention.confidence,
                r.source = mention.source
        )
        FOREACH (ref IN row.dataset_refs |
            MERGE (d:Dataset {source: ref.source, external_id: ref.external_id})
            MERGE (p)-[:CITES_DATASET]->(d)
        )
        """,
        rows=rows,
    )


def _upsert_datasets_batch(tx, rows: List[dict]) -> None:
    tx.run(
        """
        UNWIND $rows AS row
        MERGE (d:Dataset {source: row.source, external_id: row.external_id})
        SET d.title = row.title,
            d.summary = row.summary,
            d.organism = row.organism,
            d.sample_count = row.sample_count,
            d.platform = row.platform,
            d.gse = row.gse,
            d.pub_date = row.pub_date,
            d.url = row.url,
            d.raw_json = row.raw_json,
            d.embedding = coalesce(row.embedding, d.embedding),
            d.embedding_model = coalesce(row.embedding_model, d.embedding_model),
            d.updated_at = timestamp()
        FOREACH (mention IN row.mentions |
            MERGE (c:Concept {id: mention.id})
            SET c.name = mention.name,
                c.ontology = mention.ontology
            MERGE (d)-[r:MENTIONS]->(c)
            SET r.matched_terms = mention.matched_terms,
                r.fields = mention.fields,
                r.confidence = mention.confidence,
                r.source = mention.source
        )
        """,
        rows=rows,
    )


def _build_mentions(
    matcher: Optional[OntologyMatcher],
    title: Optional[str],
    summary: Optional[str],
) -> List[dict]:
    if not matcher:
        return []
    mentions: Dict[str, dict] = {}
    for field, text in (("title", title), ("summary", summary)):
        if not text:
            continue
        for mention in matcher.extract(text, field):
            existing = mentions.get(mention["id"])
            if not existing:
                mentions[mention["id"]] = mention
                continue
            existing["confidence"] = max(existing["confidence"], mention["confidence"])
            existing["matched_terms"] = sorted(
                set(existing["matched_terms"]).union(mention["matched_terms"])
            )
            existing["fields"] = sorted(set(existing["fields"]).union(mention["fields"]))
    return list(mentions.values())


def _extract_dataset_refs(text: str) -> List[dict]:
    if not text:
        return []
    refs = []
    patterns = [
        ("GEO", r"\bGSE\d+\b"),
        ("GEO", r"\bGDS\d+\b"),
        ("SRA", r"\bSRP\d+\b"),
        ("SRA", r"\bSRR\d+\b"),
        ("SRA", r"\bSRS\d+\b"),
        ("SRA", r"\bSRX\d+\b"),
    ]
    for source, pattern in patterns:
        for match in re.findall(pattern, text):
            refs.append({"source": source, "external_id": match})
    dedup = {}
    for ref in refs:
        dedup[(ref["source"], ref["external_id"])] = ref
    return list(dedup.values())


def _truncate_text(text: str) -> str:
    max_chars = int(os.getenv("ONTOLOGY_MATCH_MAX_CHARS", "12000"))
    if len(text) <= max_chars:
        return text
    return text[:max_chars]


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest PubMed/GEO/SRA into Neo4j.")
    parser.add_argument("--term", required=True, help="Search term for E-utilities.")
    parser.add_argument("--limit", type=int, default=200, help="Max records per source.")
    parser.add_argument(
        "--years",
        type=int,
        default=None,
        help="Limit by publication date (e.g., 10 for last 10 years).",
    )
    parser.add_argument(
        "--since-days",
        type=int,
        default=None,
        help="Limit by publication date (e.g., 7 for last 7 days).",
    )
    parser.add_argument(
        "--since-date",
        type=str,
        default=None,
        help="Limit by publication date from YYYY/MM/DD to today.",
    )
    parser.add_argument(
        "--state-file",
        type=str,
        default=None,
        help="Path to state JSON for incremental runs.",
    )
    parser.add_argument(
        "--sources",
        default="pubmed,geo,sra",
        help="Comma-separated list: pubmed,geo,sra",
    )
    args = parser.parse_args()

    matcher = load_ontology_matcher(os.getenv("ONTOLOGY_DICTS"))

    neo4j_host = os.getenv("NEO4J_HOST", "localhost")
    neo4j_port = os.getenv("NEO4J_PORT", "7687")
    neo4j_user = os.getenv("NEO4J_USER", "neo4j")
    neo4j_password = os.getenv("NEO4J_PASSWORD", "ontexa_secure_password")
    uri = f"bolt://{neo4j_host}:{neo4j_port}"

    driver = GraphDatabase.driver(uri, auth=(neo4j_user, neo4j_password))
    sources = {s.strip().lower() for s in args.sources.split(",") if s.strip()}

    date_range: Optional[Tuple[str, str]] = None
    today = date.today()
    if args.state_file:
        state_path = os.path.expanduser(args.state_file)
        if os.path.exists(state_path):
            try:
                with open(state_path, "r", encoding="utf-8") as handle:
                    state = json.load(handle)
                since_date = state.get("last_run_date")
                if since_date:
                    args.since_date = since_date
            except Exception:
                pass
    if args.since_date:
        date_range = (args.since_date, today.strftime("%Y/%m/%d"))
    elif args.since_days:
        start = today - timedelta(days=args.since_days)
        date_range = (start.strftime("%Y/%m/%d"), today.strftime("%Y/%m/%d"))
    elif args.years:
        end_year = int(os.getenv("CURRENT_YEAR", str(today.year)))
        start_year = end_year - args.years
        date_range = (f"{start_year}/01/01", f"{end_year}/12/31")

    with driver.session() as session:
        if "pubmed" in sources:
            count = ingest_pubmed(session, matcher, args.term, args.limit, date_range)
            print(f"✅ PubMed ingested: {count}")
        if "geo" in sources:
            count = ingest_geo(session, matcher, args.term, args.limit, date_range)
            print(f"✅ GEO ingested: {count}")
        if "sra" in sources:
            count = ingest_sra(session, matcher, args.term, args.limit, date_range)
            print(f"✅ SRA ingested: {count}")

    if args.state_file:
        state_path = os.path.expanduser(args.state_file)
        try:
            with open(state_path, "w", encoding="utf-8") as handle:
                json.dump({"last_run_date": today.strftime("%Y/%m/%d")}, handle)
        except Exception:
            pass

    driver.close()


if __name__ == "__main__":
    main()
