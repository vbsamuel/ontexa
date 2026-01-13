// Quick health / volume checks
MATCH (p:Paper) RETURN count(p) AS papers;
MATCH (d:Dataset) RETURN count(d) AS datasets;
MATCH (c:Concept) RETURN count(c) AS concepts;
MATCH ()-[r:MENTIONS]->() RETURN count(r) AS mentions;
