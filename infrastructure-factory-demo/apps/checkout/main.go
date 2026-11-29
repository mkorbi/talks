// checkout is the sample service of the Infrastructure Factory demo.
//
// It serves /healthz, /readyz and one business endpoint (/api/checkout) backed
// by Postgres, exposes Prometheus metrics on /metrics and sends OTel traces
// when OTEL_EXPORTER_OTLP_ENDPOINT is set.
//
// FAULT=pool (baked into the checkout:faulty image) misconfigures the database
// connection pool: one connection, leaked at startup. Every later acquire times
// out, so readiness fails and checkout requests return errors.
//
// `checkout loadgen <url>` runs a tiny traffic generator against a checkout URL.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"math/rand/v2"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promauto"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.26.0"
)

var (
	version = env("SERVICE_VERSION", "dev")
	fault   = os.Getenv("FAULT")

	requests = promauto.NewCounterVec(prometheus.CounterOpts{
		Name: "checkout_http_requests_total", Help: "HTTP requests by route and status code.",
	}, []string{"route", "code"})
	duration = promauto.NewHistogramVec(prometheus.HistogramOpts{
		Name: "checkout_http_request_duration_seconds", Help: "HTTP request latency.",
		Buckets: []float64{.005, .01, .025, .05, .1, .25, .5, 1, 2.5},
	}, []string{"route"})
	poolErrors = promauto.NewCounter(prometheus.CounterOpts{
		Name: "checkout_db_pool_acquire_errors_total", Help: "Failed attempts to get a database connection from the pool.",
	})
	ready = promauto.NewGauge(prometheus.GaugeOpts{
		Name: "checkout_ready", Help: "1 when the last readiness check passed.",
	})
	buildInfo = promauto.NewGaugeVec(prometheus.GaugeOpts{
		Name: "checkout_build_info", Help: "Version and fault mode of the running build.",
	}, []string{"version", "fault"})
)

func env(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, nil)))
	if len(os.Args) > 1 && os.Args[1] == "loadgen" {
		loadgen(os.Args[2:])
		return
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	shutdownTracing := setupTracing(ctx)
	defer shutdownTracing()

	buildInfo.WithLabelValues(version, fault).Set(1)

	pool, err := openPool(ctx)
	if err != nil {
		slog.Error("database pool", "err", err)
		os.Exit(1)
	}
	s := &server{pool: pool}

	// Keep the readiness gauge current even when nobody probes.
	go func() {
		for {
			s.checkReady(ctx)
			select {
			case <-ctx.Done():
				return
			case <-time.After(5 * time.Second):
			}
		}
	}()

	srv := &http.Server{Addr: ":" + env("PORT", "8080"), Handler: s.routes(), ReadHeaderTimeout: 5 * time.Second}
	go func() {
		<-ctx.Done()
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutdownCtx)
	}()
	slog.Info("checkout listening", "addr", srv.Addr, "version", version, "fault", fault, "database", pool != nil)
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		slog.Error("server", "err", err)
		os.Exit(1)
	}
}

// openPool returns nil when no database is configured.
func openPool(ctx context.Context) (*pgxpool.Pool, error) {
	host := os.Getenv("DATABASE_HOST")
	if host == "" {
		return nil, nil
	}
	dsn := fmt.Sprintf("postgres://%s:%s@%s:%s/%s?sslmode=disable",
		os.Getenv("DATABASE_USER"), os.Getenv("DATABASE_PASSWORD"), host,
		env("DATABASE_PORT", "5432"), env("DATABASE_NAME", "app"))
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		return nil, err
	}
	cfg.MaxConns = 4
	if fault == "pool" {
		cfg.MaxConns = 1
	}
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, err
	}

	initCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	for {
		_, err = pool.Exec(initCtx, `CREATE TABLE IF NOT EXISTS orders (
			id bigserial PRIMARY KEY, items int NOT NULL, total_cents int NOT NULL,
			created_at timestamptz NOT NULL DEFAULT now())`)
		if err == nil || initCtx.Err() != nil {
			break
		}
		slog.Warn("waiting for database", "err", err)
		time.Sleep(2 * time.Second)
	}
	if err != nil {
		return nil, err
	}

	if fault == "pool" {
		// The bug: a connection taken for a "warm-up" query is never released.
		if _, err := pool.Acquire(ctx); err != nil {
			return nil, err
		}
		slog.Warn("FAULT=pool: leaked the only pool connection")
	}
	return pool, nil
}

type server struct{ pool *pgxpool.Pool }

func (s *server) routes() *http.ServeMux {
	checkout := otelhttp.NewHandler(instrument("/api/checkout", s.checkout), "checkout")
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprintln(w, "ok") })
	mux.HandleFunc("GET /readyz", s.readyz)
	mux.Handle("GET /api/checkout", checkout)
	mux.Handle("POST /api/checkout", checkout)
	mux.Handle("GET /metrics", promhttp.Handler())
	mux.HandleFunc("GET /{$}", s.index)
	return mux
}

func (s *server) ping(ctx context.Context) error {
	if s.pool == nil {
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
	defer cancel()
	conn, err := s.pool.Acquire(ctx)
	if err != nil {
		poolErrors.Inc()
		return fmt.Errorf("acquire connection: %w", err)
	}
	defer conn.Release()
	return conn.Ping(ctx)
}

func (s *server) checkReady(ctx context.Context) error {
	err := s.ping(ctx)
	if err != nil {
		ready.Set(0)
	} else {
		ready.Set(1)
	}
	return err
}

func (s *server) readyz(w http.ResponseWriter, r *http.Request) {
	if err := s.checkReady(r.Context()); err != nil {
		http.Error(w, "not ready: "+err.Error(), http.StatusServiceUnavailable)
		return
	}
	fmt.Fprintln(w, "ready")
}

func (s *server) checkout(w http.ResponseWriter, r *http.Request) int {
	items, _ := strconv.Atoi(r.URL.Query().Get("items"))
	if items <= 0 {
		items = 1 + rand.IntN(5)
	}
	total := items * 1299
	order := map[string]any{"items": items, "totalCents": total, "version": version}

	if s.pool != nil {
		ctx, cancel := context.WithTimeout(r.Context(), 500*time.Millisecond)
		defer cancel()
		conn, err := s.pool.Acquire(ctx)
		if err != nil {
			poolErrors.Inc()
			http.Error(w, "database unavailable: "+err.Error(), http.StatusInternalServerError)
			return http.StatusInternalServerError
		}
		defer conn.Release()
		var id int64
		if err := conn.QueryRow(ctx, `INSERT INTO orders (items, total_cents) VALUES ($1, $2) RETURNING id`, items, total).Scan(&id); err != nil {
			http.Error(w, "insert order: "+err.Error(), http.StatusInternalServerError)
			return http.StatusInternalServerError
		}
		order["orderId"] = id
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(order)
	return http.StatusOK
}

func (s *server) index(w http.ResponseWriter, r *http.Request) {
	status := "ready"
	if err := s.ping(r.Context()); err != nil {
		status = "NOT READY: " + err.Error()
	}
	db := "none"
	if s.pool != nil {
		db = os.Getenv("DATABASE_HOST")
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	fmt.Fprintf(w, `<!doctype html><title>checkout</title>
<body style="font:20px system-ui;background:#111;color:#eee;padding:2em">
<h1>checkout <small style="color:#888">%s</small></h1>
<p>status: <b>%s</b></p><p>database: %s</p>
<p><a style="color:#6cf" href="/api/checkout">/api/checkout</a> · <a style="color:#6cf" href="/metrics">/metrics</a></p>`,
		version, status, db)
}

type statusFunc func(http.ResponseWriter, *http.Request) int

func instrument(route string, h statusFunc) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		code := h(w, r)
		duration.WithLabelValues(route).Observe(time.Since(start).Seconds())
		requests.WithLabelValues(route, strconv.Itoa(code)).Inc()
	})
}

func setupTracing(ctx context.Context) func() {
	if os.Getenv("OTEL_EXPORTER_OTLP_ENDPOINT") == "" {
		return func() {}
	}
	exp, err := otlptracehttp.New(ctx)
	if err != nil {
		slog.Warn("tracing disabled", "err", err)
		return func() {}
	}
	res, _ := resource.Merge(resource.Default(), resource.NewWithAttributes(semconv.SchemaURL,
		semconv.ServiceName(env("OTEL_SERVICE_NAME", "checkout")),
		semconv.ServiceVersion(version),
		attribute.String("checkout.fault", fault)))
	tp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exp), sdktrace.WithResource(res))
	otel.SetTracerProvider(tp)
	otel.SetTextMapPropagator(propagation.TraceContext{})
	return func() {
		c, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		_ = tp.Shutdown(c)
	}
}

// loadgen sends steady traffic to a checkout URL: checkout loadgen <url> [rps]
func loadgen(args []string) {
	if len(args) < 1 {
		fmt.Fprintln(os.Stderr, "usage: checkout loadgen <url> [requests-per-second]")
		os.Exit(2)
	}
	target, rps := args[0], 2.0
	if len(args) > 1 {
		if v, err := strconv.ParseFloat(args[1], 64); err == nil && v > 0 {
			rps = v
		}
	}
	client := &http.Client{Timeout: 2 * time.Second}
	tick := time.NewTicker(time.Duration(float64(time.Second) / rps))
	slog.Info("loadgen started", "target", target, "rps", rps)
	ok, failed := 0, 0
	for range tick.C {
		resp, err := client.Get(target)
		if err == nil && resp.StatusCode < 400 {
			ok++
		} else {
			failed++
		}
		if resp != nil {
			_ = resp.Body.Close()
		}
		if (ok+failed)%60 == 0 {
			slog.Info("loadgen", "ok", ok, "failed", failed)
		}
	}
}
