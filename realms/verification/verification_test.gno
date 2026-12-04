package verification

import (
	"strings"
	"testing"
)

func TestRegistry(cur realm, t *testing.T) {
	if Count() != 0 {
		t.Fatal("expected empty registry")
	}
	hash := "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
	if Render(hash) != "# RealmProof Evidence Registry\n\nEvidence digest not found.\n" {
		t.Fatal("expected digest lookup to report missing")
	}
	index := RegisterEvidence(cross(cur), hash)
	if index != 1 || Count() != 1 || !HasEvidence(hash) {
		t.Fatal("failed to register evidence")
	}
	if Render(hash) != "# RealmProof Evidence Registry\n\nRegistered evidence digest: `"+hash+"`\n" {
		t.Fatal("expected digest lookup to report the stored hash")
	}
}

func TestPublicReport(cur realm, t *testing.T) {
	hash := "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
	source := "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
	RegisterEvidence(cross(cur), hash)
	before := Count()
	RegisterReport(cross(cur), hash, source, "failed", 2, 3)
	RegisterDetailedReport(cross(cur), hash, source, "failed", 2, 3,
		"{\n  \"expected\": 100,\n  \"observed\": 95\n}\n# not a heading")
	if Count() != before {
		t.Fatal("report must reuse the existing digest registration")
	}
	page := Render(hash)
	for _, expected := range []string{
		"## Execution report", "Verdict: **failed**", "Assertions matched: 2 of 3",
		"Execution: local Gno", "Publisher:", source, hash,
		"### Expected and observed values", `"expected": 100`, `"observed": 95`, "\n    # not a heading",
	} {
		if !strings.Contains(page, expected) {
			t.Fatalf("missing report field: %s", expected)
		}
	}
	if !strings.Contains(Render(""), ":"+hash) {
		t.Fatal("report missing from registry index")
	}
}

func TestDetailedReportAtSizeLimit(cur realm, t *testing.T) {
	hash := "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
	source := "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
	RegisterDetailedReport(cross(cur), hash, source, "passed", 1, 1, strings.Repeat("x", 8192))
}
