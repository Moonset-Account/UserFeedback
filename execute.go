package secalloc

// execute replays a start schedule over a fresh, all-virgin arena.  Requests
// that cannot be honored at replay time are recorded as failed actions.
func execute(cfg Config, reqs []Request, starts []int) (*Run, error) {
	st := newState(cfg)
	run := &Run{
		Config:   cfg,
		Requests: append([]Request(nil), reqs...),
		Starts:   append([]int(nil), starts...),
		Actions:  make([]Action, 0, len(reqs)),
	}
	for i, req := range reqs {
		act, err := apply(st, req, starts[i])
		act.Index = i
		act.Request = req
		if err != nil {
			// A failed request leaves no placement or byte counts
			// behind; only the reason is observable.
			act = Action{Index: i, Request: req, Success: false, Reason: err.Error(),
				Start: -1, EraseStart: -1, ZeroStart: -1}
		} else {
			act.Success = true
			run.Successes++
			run.ZeroBytes += act.zeroBytes()
		}
		run.Actions = append(run.Actions, act)
	}
	run.Owners = append([]Tenant(nil), st.owners...)
	run.Live = st.liveViews()
	return run, nil
}
