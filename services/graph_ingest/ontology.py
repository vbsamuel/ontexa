import json
import re
import os
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

try:
    import ahocorasick  # type: ignore
except Exception:
    ahocorasick = None


@dataclass(frozen=True)
class OntologyEntry:
    concept_id: str
    name: str
    ontology: str


class OntologyMatcher:
    def __init__(self, entries: Iterable[OntologyEntry], synonyms: Dict[str, OntologyEntry]) -> None:
        self._entries = list(entries)
        self._synonyms = synonyms
        self._phrase_terms: List[Tuple[str, OntologyEntry]] = []
        self._word_terms: Dict[str, OntologyEntry] = {}
        for term, entry in self._synonyms.items():
            if " " in term or "-" in term:
                self._phrase_terms.append((term, entry))
            else:
                self._word_terms[term] = entry

    def extract(self, text: str, field: str) -> List[dict]:
        if not text:
            return []
        text_norm = " ".join(text.lower().split())
        tokens = set(re.findall(r"[a-z0-9]+", text_norm))
        mentions: Dict[str, dict] = {}

        for term, entry in self._word_terms.items():
            if term in tokens:
                mentions.setdefault(
                    entry.concept_id,
                    _new_mention(entry, field, term, 0.7),
                )

        padded = f" {text_norm} "
        for term, entry in self._phrase_terms:
            if f" {term} " in padded or term in text_norm:
                mention = mentions.setdefault(
                    entry.concept_id,
                    _new_mention(entry, field, term, 0.7),
                )
                mention["matched_terms"].add(term)
                mention["fields"].add(field)

        return _finalize_mentions(mentions)


class AhoOntologyMatcher:
    def __init__(self, entries: Iterable[OntologyEntry], synonyms: Dict[str, OntologyEntry]) -> None:
        if ahocorasick is None:
            raise RuntimeError("pyahocorasick not available")
        self._entries = list(entries)
        self._synonyms = synonyms
        self._automaton = ahocorasick.Automaton()
        for term, entry in synonyms.items():
            self._automaton.add_word(term, (term, entry))
        self._automaton.make_automaton()

    def extract(self, text: str, field: str) -> List[dict]:
        if not text:
            return []
        text_norm = _normalize_text(text)
        mentions: Dict[str, dict] = {}
        for end_idx, (term, entry) in self._automaton.iter(text_norm):
            start_idx = end_idx - len(term) + 1
            if not _is_word_boundary(text_norm, start_idx, end_idx):
                continue
            mention = mentions.setdefault(
                entry.concept_id,
                _new_mention(entry, field, term, 0.75),
            )
            mention["matched_terms"].add(term)
            mention["fields"].add(field)
        return _finalize_mentions(mentions)


def load_ontology_matcher(paths: Optional[str], matcher_type: Optional[str] = None) -> Optional[object]:
    if not paths:
        return None
    entries: List[OntologyEntry] = []
    synonyms: Dict[str, OntologyEntry] = {}
    min_len = int(os.getenv("ONTOLOGY_MIN_TERM_LEN", "3"))
    stop_terms = {term.strip().lower() for term in os.getenv("ONTOLOGY_STOP_TERMS", "").split(",") if term.strip()}
    for path in [p.strip() for p in paths.split(",") if p.strip()]:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                concept_id = record.get("id")
                name = record.get("name")
                ontology = record.get("ontology")
                if not concept_id or not name or not ontology:
                    continue
                entry = OntologyEntry(concept_id=concept_id, name=name, ontology=ontology)
                entries.append(entry)
                all_terms = [name] + record.get("synonyms", [])
                for term in all_terms:
                    term_norm = _normalize_term(term)
                    if (
                        term_norm
                        and len(term_norm) >= min_len
                        and term_norm not in stop_terms
                        and term_norm not in synonyms
                    ):
                        synonyms[term_norm] = entry
    if not entries:
        return None
    matcher_type = (matcher_type or os.getenv("ONTOLOGY_MATCHER", "aho")).lower()
    if matcher_type == "aho" and ahocorasick is not None:
        return AhoOntologyMatcher(entries, synonyms)
    return OntologyMatcher(entries, synonyms)


def _normalize_term(term: str) -> str:
    return " ".join(term.lower().strip().split())


def _normalize_text(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def _is_word_boundary(text: str, start: int, end: int) -> bool:
    before = text[start - 1] if start > 0 else " "
    after = text[end + 1] if end + 1 < len(text) else " "
    return not before.isalnum() and not after.isalnum()


def _new_mention(entry: OntologyEntry, field: str, matched_term: str, confidence: float) -> dict:
    return {
        "id": entry.concept_id,
        "name": entry.name,
        "ontology": entry.ontology,
        "matched_terms": {matched_term},
        "fields": {field},
        "confidence": confidence,
        "source": "string_match",
    }


def _finalize_mentions(raw: Dict[str, dict]) -> List[dict]:
    mentions: List[dict] = []
    for mention in raw.values():
        mention["matched_terms"] = sorted(mention["matched_terms"])
        mention["fields"] = sorted(mention["fields"])
        mentions.append(mention)
    return mentions
