// Command demo prints one synthetic message travelling old -> new -> rewrite
// -> old through the wirebridge library, one row per field, using only local
// in-memory data.
package main

import (
	"fmt"
	"log"

	bridge "example.com/wirebridge"
)

func main() {
	schema := &bridge.Schema{
		Renumbers: []bridge.Renumber{{From: 7, To: 9}},
		Splits: []bridge.Split{
			{From: 5, Into: []bridge.Num{10, 11, 12}, Sep: []byte("/")},
		},
	}

	old := bridge.Message{Records: []bridge.Record{
		{Num: 1, Value: []byte("alpha")},
		{Num: 5, Value: []byte("addr/line/city")},
		{Num: 10, Value: []byte("unknown-old-10")},
		{Num: 7, Value: []byte("42")},
		{Num: 5, Value: []byte("box//zone")},
	}}

	fmt.Println("OLD SCHEMA")
	printOld(old)

	mid, err := schema.OldToNew(old)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println("\nNEW SCHEMA  (M = mapped from a rule, C = carried unknown field)")
	printNew(mid)

	if _, err := mid.Flat(); err != nil {
		fmt.Printf("\nNEW SCHEMA FLAT VIEW: rejected\n  %v\n", err)
	}

	// A new-version agent rewrites the middle component of the first composite
	// occurrence (new field 11, record index 2) and the renumbered field
	// (new field 9, record index 5).
	mid, err = mid.WithValueAt(2, []byte("LINE"))
	if err != nil {
		log.Fatal(err)
	}
	mid, err = mid.WithValueAt(5, []byte("43"))
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println("\nNEW SCHEMA AFTER REWRITE")
	printNew(mid)

	back, err := schema.NewToOld(mid)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println("\nBACK IN OLD SCHEMA")
	printOld(back)
}

func printOld(m bridge.Message) {
	for i, r := range m.Records {
		fmt.Printf("  [%d] field %-3d value %q\n", i, r.Num, r.Value)
	}
}

func printNew(m bridge.NewMessage) {
	for i, r := range m.Records {
		src := "M"
		if r.Src == bridge.SourceCarried {
			src = "C"
		}
		fmt.Printf("  [%d] field %-3d value %q  %s\n", i, r.Num, r.Value, src)
	}
}
