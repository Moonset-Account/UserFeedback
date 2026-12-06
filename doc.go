// Package readahead solves the constrained container-startup page-read-ahead
// planning problem described by the workspace task.
//
// The planner accepts at most 12 ordered touch events, page layer/offset
// locations, read latency parameters, and a resident-page limit. It returns a
// minimum-total-blocking schedule of non-overlapping contiguous segment reads,
// cache evictions, and the actual start/end times of every touch wait.
//
// The implementation uses only the Go standard library and performs an exact
// event-driven shortest-path search over timeline, cache, and in-flight-read
// states. All validation data in the repository is synthetic and local.
package readahead
