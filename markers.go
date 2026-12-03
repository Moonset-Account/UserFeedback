package consentring

// markerCell is the per-output-position classification before adjacent
// equal cells are coalesced into Markers.
type markerCell struct {
	reason Reason
	detail string
}

// buildMarkers coalesces adjacent cells with identical (reason, detail) into
// contiguous Marker segments. The returned slice partitions the input cells
// exactly: the first marker starts at offset 0 and the last marker ends at
// len(cells).
func buildMarkers(cells []markerCell) []Marker {
	n := len(cells)
	if n == 0 {
		return nil
	}
	markers := make([]Marker, 0, 4)
	start := 0
	for i := 1; i <= n; i++ {
		if i < n && cells[i].reason == cells[start].reason && cells[i].detail == cells[start].detail {
			continue
		}
		markers = append(markers, Marker{
			Offset: start,
			Length: i - start,
			Reason: cells[start].reason,
			Detail: cells[start].detail,
		})
		start = i
	}
	return markers
}
