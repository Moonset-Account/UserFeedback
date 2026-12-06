// Command demo runs one offline envelope-migration walk and prints each step.
// It uses only synthetic keys and in-memory storage; it never touches real
// accounts, devices, or networks.
package main

import (
	"fmt"
	"log"

	env "envelope-migration"
)

func main() {
	keys := env.NewSyntheticKeyModule()
	keys.AddMaster(env.MasterKeyID("master-old"), []byte("old-master-material-000"))
	keys.AddMaster(env.MasterKeyID("master-new"), []byte("new-master-material-111"))

	dataKey := []byte("0123456789abcdef0123456789abcdef")
	oldEnv, err := keys.Wrap("master-old", "dk-1", dataKey)
	if err != nil {
		log.Fatalf("wrap: %v", err)
	}

	cipher := []byte("example block ciphertext, never rewritten by migration")
	digest := env.DigestOf(cipher)

	store := env.NewMemoryStore()
	mig := env.New(keys, store)

	in := env.Input{
		BlockID:      "block-demo",
		Digest:       digest,
		DataKeyID:    "dk-1",
		OldMaster:    "master-old",
		OldEnvelopes: []env.Envelope{oldEnv},
		NewMaster:    "master-new",
		Ciphertext:   cipher,
	}
	if err := mig.Begin(in); err != nil {
		log.Fatalf("begin: %v", err)
	}

	steps, err := mig.Run(in.BlockID)
	if err != nil {
		for _, s := range steps {
			fmt.Printf("step: %-24s -> %s (%s)\n", s.Outcome, s.State, s.Reason)
		}
		log.Fatalf("run: %v", err)
	}
	for _, s := range steps {
		fmt.Printf("step: %-24s -> %s (%s)\n", s.Outcome, s.State, s.Reason)
	}

	if err := mig.VerifyCiphertextDigest(in.BlockID, cipher); err != nil {
		log.Fatalf("ciphertext invariant broken: %v", err)
	}
	fmt.Println("ciphertext digest unchanged")

	rep, err := mig.RetirementReport("master-old")
	if err != nil {
		log.Fatalf("report: %v", err)
	}
	fmt.Println(rep.String())
}
