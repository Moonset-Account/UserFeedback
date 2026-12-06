// Package framesched plans cyclic TDD slot directions for a small group of
// adjacent base stations that share one repeating frame.
//
// Each station receives a per-slot direction (Idle, Uplink or Downlink).
// The planner enforces:
//
//   - adjacency edges: adjacent stations may not use opposite active
//     directions (one Uplink, the other Downlink) in the same slot;
//   - per-station minimum Uplink/Downlink quotas;
//   - a specified silent GuardSlots run inserted at every Uplink<->Downlink
//     change, including the change crossing the frame-end -> frame-start
//     boundary;
//   - a maximum cyclic service gap (MaxServiceGap, the slot distance between
//     consecutive service slots), counted across the frame wrap;
//   - an optional absolute Anchor pinning one synchronization slot of one
//     station to a fixed direction, which fixes the frame phase against
//     otherwise rotation-equivalent solutions.
//
// Solve searches frame lengths ascending from a proven lower bound up to
// Problem.MaxFrameLen and returns the shortest feasible period together with
// each station's slot grid and actual maximum service interval. The solver
// is complete for the modelled constraints and uses only the Go standard
// library.
package framesched
