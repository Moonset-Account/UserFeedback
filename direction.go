package framesched

// Direction is the slot direction assigned to one base station in one frame slot.
type Direction int8

const (
	// Idle means the station is silent in this slot (空闲).
	Idle Direction = 0
	// Uplink means the station receives from terminals (上行).
	Uplink Direction = 1
	// Downlink means the station transmits to terminals (下行).
	Downlink Direction = 2
)

// Valid reports whether d is one of the three supported directions.
func (d Direction) Valid() bool {
	return d == Idle || d == Uplink || d == Downlink
}

// String returns the compact single-letter rendering used in grids:
// "I" for idle, "U" for uplink and "D" for downlink.
func (d Direction) String() string {
	switch d {
	case Uplink:
		return "U"
	case Downlink:
		return "D"
	case Idle:
		return "I"
	default:
		return "?"
	}
}

// ParseDirection parses the compact letters "I", "U", "D"
// (case-insensitive; the full words "idle", "uplink", "downlink" are accepted).
func ParseDirection(s string) (Direction, error) {
	switch s {
	case "I", "i", "idle", "Idle", "IDLE":
		return Idle, nil
	case "U", "u", "uplink", "Uplink", "UPLINK":
		return Uplink, nil
	case "D", "d", "downlink", "Downlink", "DOWNLINK":
		return Downlink, nil
	default:
		return Idle, &InvalidInputError{Field: "direction", Value: s, Reason: `want one of I/U/D`}
	}
}

// slotMask is a 3-bit set of allowed Direction values for one slot.
// Bit 0 = Idle, bit 1 = Uplink, bit 2 = Downlink.
type slotMask uint8

const (
	maskIdle     slotMask = 1 << iota // 0b001
	maskUplink                        // 0b010
	maskDownlink                      // 0b100
	maskAll      = maskIdle | maskUplink | maskDownlink
)

func directionBit(d Direction) slotMask {
	switch d {
	case Uplink:
		return maskUplink
	case Downlink:
		return maskDownlink
	default:
		return maskIdle
	}
}

// projectionMask returns the directions a neighbor may use in a slot where
// this station is assigned d under the adjacency rule: adjacent stations may
// not use opposite active directions.
//
//	this station U -> neighbor may be I or U
//	this station D -> neighbor may be I or D
//	this station I -> neighbor may be I, U or D
func projectionMask(d Direction) slotMask {
	switch d {
	case Uplink:
		return maskIdle | maskUplink
	case Downlink:
		return maskIdle | maskDownlink
	default:
		return maskAll
	}
}

// opposite reports whether two active directions are the forbidden
// uplink/downlink pair across an adjacency edge.
func opposite(a, b Direction) bool {
	return (a == Uplink && b == Downlink) || (a == Downlink && b == Uplink)
}
