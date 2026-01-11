package main

import (
    "database/sql"
    "encoding/json"
    "fmt"
    "net/http"
    "net/url"
    "os"
    "strconv"
    "strings"
    "time"

    "github.com/gin-gonic/gin"
    _ "github.com/lib/pq"
)

var db *sql.DB

func init() {
    dbHost := os.Getenv("DB_HOST")
    dbPort := os.Getenv("DB_PORT")
    dbUser := os.Getenv("DB_USER")
    dbPassword := os.Getenv("DB_PASSWORD")
    dbName := os.Getenv("DB_NAME")

    if dbHost == "" || dbPort == "" || dbUser == "" || dbPassword == "" || dbName == "" {
        fmt.Println("⚠️  Database env vars missing; skipping DB connection.")
        return
    }

    psqlInfo := fmt.Sprintf("host=%s port=%s user=%s password=%s dbname=%s sslmode=disable",
        dbHost,
        dbPort,
        dbUser,
        dbPassword,
        dbName,
    )

    var err error
    db, err = sql.Open("postgres", psqlInfo)
    if err != nil {
        panic(err)
    }

    err = db.Ping()
    if err != nil {
        panic(err)
    }

    fmt.Println("✅ Connected to PostgreSQL")
}

func healthHandler(c *gin.Context) {
    c.JSON(200, gin.H{
        "status": "ok",
        "service": "go-ingest",
        "port": 8081,
    })
}

type esearchResponse struct {
    ESearchResult struct {
        IDList []string `json:"idlist"`
    } `json:"esearchresult"`
}

type esummaryResponse struct {
    Result map[string]json.RawMessage `json:"result"`
}

type esummaryItem struct {
    Accession string `json:"accession"`
    Title     string `json:"title"`
    Summary   string `json:"summary"`
    Taxon     string `json:"taxon"`
    Samples   int    `json:"n_samples"`
    Platform  string `json:"gpl"`
    GSE       string `json:"gse"`
    PubDate   string `json:"pdat"`
    RDate     string `json:"rdat"`
}

func fetchJSON(url string, target interface{}) error {
    for attempt := 0; attempt < 3; attempt++ {
        resp, err := http.Get(url)
        if err != nil {
            return err
        }
        if resp.StatusCode == http.StatusTooManyRequests {
            resp.Body.Close()
            time.Sleep(time.Duration(attempt+1) * 600 * time.Millisecond)
            continue
        }
        defer resp.Body.Close()
        if resp.StatusCode < 200 || resp.StatusCode >= 300 {
            return fmt.Errorf("unexpected status: %d", resp.StatusCode)
        }
        return json.NewDecoder(resp.Body).Decode(target)
    }
    return fmt.Errorf("rate limited by GEO API")
}

func searchDatasetsHandler(c *gin.Context) {
    query := c.Query("q")
    if query == "" {
        c.JSON(400, gin.H{"error": "query parameter required"})
        return
    }

    maxParam := c.DefaultQuery("max", "20")
    mode := c.DefaultQuery("mode", "conclusion")
    limit, err := strconv.Atoi(maxParam)
    if err != nil || limit <= 0 {
        limit = 20
    }

    apiKey := os.Getenv("NCBI_API_KEY")
    email := os.Getenv("NCBI_EMAIL")
    searchParams := url.Values{}
    searchParams.Set("db", "gds")
    term := query
    switch mode {
    case "summary":
        term = fmt.Sprintf("%s[Title/Abstract]", query)
    case "conclusion":
        term = fmt.Sprintf("%s[All Fields]", query)
    case "author":
        term = fmt.Sprintf("%s[Author]", query)
    case "institution":
        term = fmt.Sprintf("%s[Affiliation]", query)
    default:
        term = fmt.Sprintf("%s[Title]", query)
    }
    searchParams.Set("term", term)
    searchParams.Set("retmax", strconv.Itoa(limit))
    searchParams.Set("retmode", "json")
    if apiKey != "" {
        searchParams.Set("api_key", apiKey)
    }
    if email != "" {
        searchParams.Set("email", email)
    }
    searchURL := fmt.Sprintf("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?%s", searchParams.Encode())

    var searchResp esearchResponse
    if err := fetchJSON(searchURL, &searchResp); err != nil {
        c.JSON(502, gin.H{"error": "failed to query GEO", "details": err.Error()})
        return
    }

    ids := searchResp.ESearchResult.IDList
    if len(ids) == 0 {
        c.JSON(200, gin.H{"query": query, "results": []gin.H{}, "count": 0})
        return
    }

    summaryParams := url.Values{}
    summaryParams.Set("db", "gds")
    summaryParams.Set("id", strings.Join(ids, ","))
    summaryParams.Set("retmode", "json")
    if apiKey != "" {
        summaryParams.Set("api_key", apiKey)
    }
    if email != "" {
        summaryParams.Set("email", email)
    }
    summaryURL := fmt.Sprintf("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?%s", summaryParams.Encode())

    var summaryResp esummaryResponse
    if err := fetchJSON(summaryURL, &summaryResp); err != nil {
        c.JSON(502, gin.H{"error": "failed to fetch GEO summaries", "details": err.Error()})
        return
    }

    results := make([]gin.H, 0, len(ids))
    for _, datasetID := range ids {
        raw, ok := summaryResp.Result[datasetID]
        if !ok {
            continue
        }
        var item esummaryItem
        if err := json.Unmarshal(raw, &item); err != nil {
            continue
        }
        accession := item.Accession
        if accession == "" {
            accession = fmt.Sprintf("GDS%s", datasetID)
        }
        pubDate := item.PubDate
        if pubDate == "" {
            pubDate = item.RDate
        }
        results = append(results, gin.H{
            "id":           accession,
            "title":        item.Title,
            "summary":      item.Summary,
            "organism":     item.Taxon,
            "sample_count": item.Samples,
            "platform":     item.Platform,
            "gse":          item.GSE,
            "pub_date":     pubDate,
            "url":          fmt.Sprintf("https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=%s", accession),
            "source":       "GEO",
        })
    }

    c.JSON(200, gin.H{
        "query":   query,
        "results": results,
        "count":   len(results),
    })
}

func main() {
    router := gin.Default()

    router.GET("/health", healthHandler)
    router.GET("/search", searchDatasetsHandler)

    fmt.Println("🚀 Go service starting on port 8081...")
    router.Run(":8081")
}
