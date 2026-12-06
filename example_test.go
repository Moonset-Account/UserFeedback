package encryptedindex_test

import (
	"context"
	"fmt"

	"encryptedindex"
)

// ExampleNewClient demonstrates the documented end-to-end public API:
// write one association through the client, encode the returned head
// capability as an opaque token, and query it through the storage-layer index.
func ExampleNewClient() {
	ctx := context.Background()
	store := encryptedindex.NewMemoryStore()

	// NewClient generates a random token HMAC key when none is supplied;
	// TokenKey lets a separate query Index reuse the same service key.
	client, err := encryptedindex.NewClient(store)
	if err != nil {
		panic(err)
	}
	key := client.TokenKey()

	tok, err := client.Add(ctx, "req-001",
		encryptedindex.Keyword("合同关键词"), encryptedindex.DocCode("DOC-001"))
	if err != nil {
		panic(err)
	}
	wire, err := tok.Encode(key)
	if err != nil {
		panic(err)
	}

	reader, err := encryptedindex.NewIndex(store, encryptedindex.WithTokenKey(key))
	if err != nil {
		panic(err)
	}
	res, err := reader.Query(ctx, wire)
	if err != nil {
		panic(err)
	}
	fmt.Println(res.Complete, res.Listed)
	// Output: true [DOC-001]
}
