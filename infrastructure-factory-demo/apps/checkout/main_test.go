package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

// Without a database every route answers; this also catches ServeMux pattern
// conflicts, which only panic at registration time.
func TestRoutesWithoutDatabase(t *testing.T) {
	srv := httptest.NewServer((&server{}).routes())
	defer srv.Close()
	for path, want := range map[string]int{
		"/": 200, "/healthz": 200, "/readyz": 200, "/api/checkout?items=2": 200, "/metrics": 200, "/nope": 404,
	} {
		resp, err := http.Get(srv.URL + path)
		if err != nil {
			t.Fatalf("GET %s: %v", path, err)
		}
		resp.Body.Close()
		if resp.StatusCode != want {
			t.Errorf("GET %s = %d, want %d", path, resp.StatusCode, want)
		}
	}
}
