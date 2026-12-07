package subtitleaudit

// auditMaster checks whether each block of the canonical best explanation is
// independently corroborated by the 总稿 (master draft). The master is not part
// of the optimization: per the statement the final is sourced from the two
// proofs and the only priced event is a proof switch. This audit is advisory
// review evidence and applies the same text-join and time-tolerance gates to
// contiguous runs of one or two master cues.
func auditMaster(master *Script, final *Script, best *Explanation, opts Options) *MasterAudit {
	audit := &MasterAudit{Available: true}
	if best == nil {
		return audit
	}
	for idx, blk := range best.Blocks {
		check := MasterBlockCheck{BlockIndex: idx}
		frLo, frHi := blk.FinalStart, blk.FinalEnd
		fText := concatenatedText(final.Cues, frLo, frHi, opts.NormalizeText)
		fStart, fEnd := span(final.Cues, frLo, frHi)

		found := false
		for mi := 0; mi < len(master.Cues) && !found; mi++ {
			for _, ks := range []int{1, 2} {
				if mi+ks > len(master.Cues) {
					continue
				}
				mText := concatenatedText(master.Cues, mi, mi+ks, opts.NormalizeText)
				if mText != fText {
					continue
				}
				mStart, mEnd := span(master.Cues, mi, mi+ks)
				if !framesWithinTolerance(fStart, fEnd, mStart, mEnd, opts.FrameTolerance) {
					continue
				}
				check.Corroborated = true
				check.Shape = shapeCode(ks)
				check.MasterStart = mi
				check.MasterEnd = mi + ks
				found = true
				break
			}
		}
		if !found {
			check.Reason = "no contiguous 1-2 cue run in master matches concatenated text and coverage tolerance"
		} else {
			audit.Corroborated++
		}
		audit.Checks = append(audit.Checks, check)
	}
	audit.AllCorroborated = audit.Corroborated == len(audit.Checks)
	return audit
}

func shapeCode(sourceCueCount int) string {
	if sourceCueCount == 2 {
		return "1:2"
	}
	return "1:1"
}
