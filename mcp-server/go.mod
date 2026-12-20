module browsernerd-mcp-server

go 1.27.0

toolchain go1.27.4

require (
	codeberg.org/TauCeti/mangle-go v0.7.0
	github.com/go-rod/rod v0.116.2
	github.com/google/uuid v1.6.0
	github.com/mark3labs/mcp-go v1.10.0
	github.com/ysmood/gson v0.7.3
	gopkg.in/yaml.v3 v3.0.1
)

require (
	bitbucket.org/creachadair/stringset v0.0.14 // indirect
	github.com/antlr4-go/antlr/v4 v4.13.1 // indirect
	github.com/google/jsonschema-go v0.4.4 // indirect
	github.com/klauspost/compress v1.21.0 // indirect
	github.com/santhosh-tekuri/jsonschema/v6 v6.0.3 // indirect
	github.com/spf13/cast v1.10.0 // indirect
	github.com/yosida95/uritemplate/v3 v3.0.2 // indirect
	// Held at v0.3.0: go-rod v0.116.2 calls fetchup.New(to, urls...), and
	// fetchup v0.4.0 changed New to New(urls...), so `go get -u` breaks the
	// build. Lift the hold when go-rod releases against fetchup >= v0.4.
	github.com/ysmood/fetchup v0.3.0 // indirect
	github.com/ysmood/goob v0.4.0 // indirect
	github.com/ysmood/gop v0.4.2 // indirect
	// Held at v0.42.4: go-rod v0.116.2 imports github.com/ysmood/got/lib/lcs,
	// which got v0.43.0 removed. Lift when go-rod drops or replaces that import.
	github.com/ysmood/got v0.42.4 // indirect
	github.com/ysmood/leakless v0.9.0 // indirect
	go.uber.org/multierr v1.11.0 // indirect
	golang.org/x/exp v0.0.0-20261218190411-d2ce13eaf1d9 // indirect
	golang.org/x/text v0.45.0 // indirect
	golang.org/x/time v0.16.0 // indirect
)
