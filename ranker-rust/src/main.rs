use actix_web::{web, App, HttpServer, HttpResponse, middleware};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

#[derive(Debug, Serialize, Deserialize, Clone)]
struct Dataset {
    id: String,
    title: Option<String>,
    summary: Option<String>,
    organism: Option<String>,
    platform: Option<String>,
    sample_count: Option<i32>,
    gse: Option<String>,
    pub_date: Option<String>,
    url: Option<String>,
    source: Option<String>,
    relevance: Option<f32>,
    quality_score: Option<f32>,
    reasons: Option<Vec<String>>,
}

#[derive(Debug, Serialize, Deserialize)]
struct RankResponse {
    ranked: Vec<Dataset>,
}

#[derive(Debug, Serialize, Deserialize)]
struct RankRequest {
    datasets: Vec<Dataset>,
    query: String,
}

async fn health() -> HttpResponse {
    HttpResponse::Ok().json(serde_json::json!({
        "status": "ok",
        "service": "rust-ranker",
        "port": 8082
    }))
}

fn tokenize(text: &str) -> Vec<String> {
    let cleaned: String = text
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c.to_ascii_lowercase() } else { ' ' })
        .collect();
    cleaned
        .split_whitespace()
        .filter(|token| !is_stopword(token))
        .map(|token| token.to_string())
        .collect()
}

fn is_stopword(token: &str) -> bool {
    const STOPWORDS: [&str; 20] = [
        "the", "and", "for", "with", "from", "that", "this", "into", "about", "data",
        "dataset", "datasets", "study", "studies", "using", "analysis", "human", "mouse",
        "disease", "patients",
    ];
    STOPWORDS.contains(&token)
}

fn has_brain_intent(tokens: &[String]) -> bool {
    let brain_terms = [
        "brain", "neuro", "cns", "cognitive", "memory", "alzheimer", "parkinson",
        "dementia", "hippocampus", "cortex", "frontal", "synaptic", "glia",
    ];
    tokens.iter().any(|token| brain_terms.contains(&token.as_str()))
}

fn has_brain_match(text: &str) -> bool {
    let brain_terms = [
        "brain", "neuro", "cns", "cognitive", "memory", "alzheimer", "parkinson",
        "dementia", "hippocampus", "cortex", "frontal", "synaptic", "glia",
    ];
    brain_terms.iter().any(|term| text.contains(term))
}

fn score_dataset(dataset: &Dataset, query_tokens: &[String]) -> (f32, Vec<String>) {
    let title = dataset.title.clone().unwrap_or_default().to_lowercase();
    let summary = dataset.summary.clone().unwrap_or_default().to_lowercase();
    let sample_count = dataset.sample_count.unwrap_or(0) as f32;
    let text_blob = format!("{} {}", title, summary);
    let brain_intent = has_brain_intent(query_tokens);
    let brain_match = has_brain_match(&text_blob);
    let mut matches: Vec<String> = Vec::new();
    for token in query_tokens {
        if title.contains(token) || summary.contains(token) {
            matches.push(token.clone());
        }
    }

    let text_score = if query_tokens.is_empty() {
        0.0
    } else {
        (matches.len() as f32 / query_tokens.len() as f32).min(1.0)
    };
    let sample_score = (sample_count / 200.0).min(1.0);
    let meta_fields = [
        dataset.summary.as_ref(),
        dataset.organism.as_ref(),
        dataset.platform.as_ref(),
        dataset.pub_date.as_ref(),
    ];
    let meta_score = meta_fields.iter().filter(|value| value.is_some()).count() as f32 / 4.0;
    let mut score = 0.55 * text_score + 0.25 * sample_score + 0.2 * meta_score;

    let mut reasons = Vec::new();
    if brain_intent && !brain_match {
        reasons.push("Filtered: no brain/CNS terms detected".to_string());
        return (0.0, reasons);
    }
    if brain_match {
        reasons.push("Brain/CNS domain match".to_string());
        score += 0.1;
    }
    if !matches.is_empty() {
        let mut unique = HashSet::new();
        let mut top = Vec::new();
        for token in matches {
            if unique.insert(token.clone()) {
                top.push(token);
            }
            if top.len() >= 4 {
                break;
            }
        }
        reasons.push(format!("Matches query terms: {}", top.join(", ")));
    }
    if sample_count > 0.0 {
        reasons.push(format!("{} samples", sample_count as i32));
    }
    if let Some(organism) = &dataset.organism {
        reasons.push(format!("Organism: {}", organism));
    }
    if let Some(platform) = &dataset.platform {
        reasons.push(format!("Platform: {}", platform));
    }
    if let Some(date) = &dataset.pub_date {
        reasons.push(format!("Published: {}", date));
    }
    (score, reasons)
}

async fn rank(req: web::Json<RankRequest>) -> HttpResponse {
    let query_tokens = tokenize(&req.query);
    let mut ranked: Vec<Dataset> = req.datasets
        .iter()
        .cloned()
        .map(|mut dataset| {
            let (score, reasons) = score_dataset(&dataset, &query_tokens);
            dataset.relevance = Some(score);
            let sample_count = dataset.sample_count.unwrap_or(0) as f32;
            let quality = (100.0 * (0.6 * score + 0.4 * (sample_count / 300.0).min(1.0))).min(100.0);
            dataset.quality_score = Some((quality * 10.0).round() / 10.0);
            dataset.reasons = Some(reasons);
            dataset
        })
        .collect();

    ranked.sort_by(|a, b| {
        b.relevance
            .unwrap_or(0.0)
            .partial_cmp(&a.relevance.unwrap_or(0.0))
            .unwrap_or(std::cmp::Ordering::Equal)
    });

    HttpResponse::Ok().json(RankResponse { ranked })
}

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    println!("🚀 Rust service starting on port 8082...");

    HttpServer::new(|| {
        App::new()
            .wrap(middleware::Logger::default())
            .route("/health", web::get().to(health))
            .route("/rank", web::post().to(rank))
    })
    .bind("127.0.0.1:8082")?
    .run()
    .await
}
