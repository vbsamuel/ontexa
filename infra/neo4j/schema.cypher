// Core constraints for graph ingestion
CREATE CONSTRAINT paper_pmid_unique IF NOT EXISTS
FOR (p:Paper)
REQUIRE p.pmid IS UNIQUE;

CREATE CONSTRAINT author_name_unique IF NOT EXISTS
FOR (a:Author)
REQUIRE a.name IS UNIQUE;

CREATE CONSTRAINT dataset_source_external_unique IF NOT EXISTS
FOR (d:Dataset)
REQUIRE (d.source, d.external_id) IS UNIQUE;

CREATE CONSTRAINT concept_id_unique IF NOT EXISTS
FOR (c:Concept)
REQUIRE c.id IS UNIQUE;

CREATE INDEX paper_pub_date IF NOT EXISTS
FOR (p:Paper)
ON (p.pub_date);

CREATE INDEX dataset_source IF NOT EXISTS
FOR (d:Dataset)
ON (d.source);

CREATE INDEX concept_ontology IF NOT EXISTS
FOR (c:Concept)
ON (c.ontology);

CREATE FULLTEXT INDEX paper_fulltext IF NOT EXISTS
FOR (p:Paper)
ON EACH [p.title, p.summary];

CREATE FULLTEXT INDEX paper_fulltext_v2 IF NOT EXISTS
FOR (p:Paper)
ON EACH [p.title, p.summary, p.abstract, p.conclusion];

CREATE FULLTEXT INDEX paper_fulltext_v3 IF NOT EXISTS
FOR (p:Paper)
ON EACH [p.title, p.summary, p.abstract, p.conclusion, p.full_text, p.methods, p.results, p.discussion];

CREATE FULLTEXT INDEX dataset_fulltext IF NOT EXISTS
FOR (d:Dataset)
ON EACH [d.title, d.summary];

CREATE FULLTEXT INDEX concept_fulltext IF NOT EXISTS
FOR (c:Concept)
ON EACH [c.name];

// Vector indexes (update `vector.dimensions` to match your embedding model)
CREATE VECTOR INDEX dataset_embedding IF NOT EXISTS
FOR (d:Dataset)
ON (d.embedding)
OPTIONS {
  indexConfig: {
    `vector.dimensions`: 768,
    `vector.similarity_function`: "cosine"
  }
};

CREATE VECTOR INDEX paper_embedding IF NOT EXISTS
FOR (p:Paper)
ON (p.embedding)
OPTIONS {
  indexConfig: {
    `vector.dimensions`: 768,
    `vector.similarity_function`: "cosine"
  }
};
