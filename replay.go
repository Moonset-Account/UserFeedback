package mailreplay

import (
	"errors"
	"fmt"
	"sort"
	"strings"
)

// copyState 是重放过程中一份副本的可变内部状态。
type copyState struct {
	id           string
	ref          string
	mailbox      string
	parentRef    string
	parentCopyID string
	born         Evidence
	birth        Content
	content      Content
	opens        []OpenRecord
	recalls      []RecallOutcome
	effective    *RecallOutcome
	lifecycle    []Evidence
}

// replayer 持有一次截止重放的全部可变状态。
type replayer struct {
	sc      Scenario
	cutoff  CutoffView
	limit   int // 包含的最后一个事件下标
	byRef   map[string]*copyState
	copies  []*copyState
	applied []AppliedEvent
	seqByID map[string]int
	copySeq int
}

// Replay 按 cutoff 重放 Scenario 的事件前缀并生成保全台账。
//
// cutoff 决定重放边界（截止事件本身包含在内）；cutoff 零值等价于 AtEnd。
// 场景结构或引用错误会返回 *ReplayError，定位到具体事件。
func Replay(sc Scenario, cutoff Cutoff) (*Report, error) {
	ids := make([]string, len(sc.Events))
	seenIDs := make(map[string]int, len(sc.Events))
	for i, ev := range sc.Events {
		id := strings.TrimSpace(ev.ID)
		if id == "" {
			id = fmt.Sprintf("event-%03d", i+1)
		}
		ids[i] = id
		if prev, ok := seenIDs[id]; ok {
			return nil, &ReplayError{
				EventID: id, Seq: i + 1, Op: "validate",
				Err: fmt.Errorf("duplicate event ID %q (first used at seq %d)", id, prev),
			}
		}
		seenIDs[id] = i + 1
	}

	limit, view, err := resolveCutoff(len(sc.Events), ids, cutoff)
	if err != nil {
		return nil, err
	}

	r := &replayer{
		sc:      sc,
		cutoff:  view,
		limit:   limit,
		byRef:   make(map[string]*copyState),
		seqByID: make(map[string]int),
	}
	for i := 0; i <= limit; i++ {
		ev := sc.Events[i]
		eid := ids[i]
		r.seqByID[eid] = i + 1
		if err := r.apply(i+1, eid, ev); err != nil {
			return nil, err
		}
	}
	return r.buildReport(), nil
}

// ReplayAll 重放场景的全部事件。
func ReplayAll(sc Scenario) (*Report, error) { return Replay(sc, AtEnd()) }

// ReplayUntilEvent 重放到指定截止事件（含）。
func ReplayUntilEvent(sc Scenario, eventID string) (*Report, error) {
	return Replay(sc, AtEvent(eventID))
}

func resolveCutoff(n int, ids []string, c Cutoff) (int, CutoffView, error) {
	switch {
	case strings.TrimSpace(c.EventID) != "":
		idx := -1
		for i, id := range ids {
			if id == c.EventID {
				idx = i
				break
			}
		}
		if idx < 0 {
			return -1, CutoffView{}, &ReplayError{
				EventID: c.EventID, Op: "cutoff",
				Err: fmt.Errorf("cutoff event %q not found in scenario", c.EventID),
			}
		}
		return idx, CutoffView{
			Mode:        "event",
			EventID:     c.EventID,
			Seq:         idx + 1,
			Description: fmt.Sprintf("截止到事件 %s（第 %d 个事件，含该事件）", c.EventID, idx+1),
		}, nil
	case c.Seq > 0:
		if c.Seq > n {
			return -1, CutoffView{}, &ReplayError{
				Seq: c.Seq, Op: "cutoff",
				Err: fmt.Errorf("cutoff seq %d exceeds event count %d", c.Seq, n),
			}
		}
		return c.Seq - 1, CutoffView{
			Mode:        "seq",
			Seq:         c.Seq,
			Description: fmt.Sprintf("截止到第 %d 个事件（含该事件）", c.Seq),
		}, nil
	default:
		return n - 1, CutoffView{
			Mode:        "end",
			Seq:         n,
			Description: fmt.Sprintf("重放全部 %d 个事件", n),
		}, nil
	}
}

func replayErr(eid string, seq int, op string, err error) error {
	return &ReplayError{EventID: eid, Seq: seq, Op: op, Err: err}
}

func (r *replayer) apply(seq int, eid string, ev Event) error {
	app := AppliedEvent{Seq: seq, EventID: eid, Kind: ev.Kind, OK: true}
	var err error
	switch ev.Kind {
	case KindDeliver:
		err = r.applyDeliver(seq, eid, ev, &app)
	case KindExpand:
		err = r.applyExpand(seq, eid, ev, &app)
	case KindForward:
		err = r.applyForward(seq, eid, ev, &app)
	case KindAnnotate:
		err = r.applyAnnotate(seq, eid, ev, &app)
	case KindOpen:
		err = r.applyOpen(seq, eid, ev, &app)
	case KindRecall:
		err = r.applyRecall(seq, eid, ev, &app)
	case "":
		err = replayErr(eid, seq, "validate", errors.New("event kind is required"))
	default:
		err = replayErr(eid, seq, "validate", fmt.Errorf("unknown event kind %q", ev.Kind))
	}
	if err != nil {
		return err
	}
	r.applied = append(r.applied, app)
	return nil
}

func (r *replayer) register(c *copyState) error {
	if _, exists := r.byRef[c.ref]; exists {
		return fmt.Errorf("duplicate copy ref %q: each tree occurrence needs a unique Ref", c.ref)
	}
	r.copySeq++
	c.id = fmt.Sprintf("COPY-%04d", r.copySeq)
	r.byRef[c.ref] = c
	r.copies = append(r.copies, c)
	return nil
}

func (r *replayer) requireCopy(ref, eid string, seq int, op string) (*copyState, error) {
	c := r.byRef[strings.TrimSpace(ref)]
	if c == nil {
		return nil, replayErr(eid, seq, op, fmt.Errorf(
			"target copy ref %q does not exist; refs must be created by an earlier deliver/expand/forward event", ref))
	}
	return c, nil
}

func (r *replayer) applyDeliver(seq int, eid string, ev Event, app *AppliedEvent) error {
	d := ev.Deliver
	if d == nil {
		return replayErr(eid, seq, string(KindDeliver), errors.New("deliver spec is required"))
	}
	ref := strings.TrimSpace(d.Ref)
	if ref == "" {
		return replayErr(eid, seq, string(KindDeliver), errors.New("deliver.ref is required"))
	}
	mailbox := NormalizeMailbox(d.Mailbox)
	if mailbox == "" {
		return replayErr(eid, seq, string(KindDeliver), errors.New("deliver.mailbox is required"))
	}
	content := OriginalContent(r.sc.Notice)
	c := &copyState{
		ref:     ref,
		mailbox: mailbox,
		born: Evidence{
			Kind: string(KindDeliver), EventID: eid, Seq: seq, Ref: ref,
			Detail: fmt.Sprintf("原始通知副本投递至邮箱 %s", mailbox),
		},
		birth:   content,
		content: cloneContent(content),
	}
	if err := r.register(c); err != nil {
		return replayErr(eid, seq, string(KindDeliver), err)
	}
	c.born.CopyID = c.id
	app.CopyIDs = []string{c.id}
	app.Message = fmt.Sprintf("创建副本 %s（Ref=%s，邮箱=%s）", c.id, c.ref, c.mailbox)
	return nil
}

func (r *replayer) applyExpand(seq int, eid string, ev Event, app *AppliedEvent) error {
	x := ev.Expand
	if x == nil {
		return replayErr(eid, seq, string(KindExpand), errors.New("expand spec is required"))
	}
	src, err := r.requireCopy(x.SourceRef, eid, seq, string(KindExpand))
	if err != nil {
		return err
	}
	if len(x.Members) == 0 {
		return replayErr(eid, seq, string(KindExpand), errors.New("expand.members must not be empty"))
	}
	ids := make([]string, 0, len(x.Members))
	for _, m := range x.Members {
		ref := strings.TrimSpace(m.Ref)
		if ref == "" {
			return replayErr(eid, seq, string(KindExpand), errors.New("expand member ref is required"))
		}
		mailbox := NormalizeMailbox(m.Mailbox)
		if mailbox == "" {
			return replayErr(eid, seq, string(KindExpand), fmt.Errorf("expand member %q mailbox is required", ref))
		}
		c := &copyState{
			ref:          ref,
			mailbox:      mailbox,
			parentRef:    src.ref,
			parentCopyID: src.id,
			born: Evidence{
				Kind: string(KindExpand), EventID: eid, Seq: seq, Ref: ref,
				Detail: fmt.Sprintf("扩组：组副本 %s（邮箱 %s）展开为成员 %s；成员继承父副本 %s 在本事件当时可见的信头与正文",
					src.id, src.mailbox, mailbox, src.id),
			},
			birth:   cloneContent(src.content),
			content: cloneContent(src.content),
		}
		if err := r.register(c); err != nil {
			return replayErr(eid, seq, string(KindExpand), err)
		}
		c.born.CopyID = c.id
		ids = append(ids, c.id)
	}
	app.CopyIDs = ids
	app.Message = fmt.Sprintf("扩组：组副本 %s 展开为 %d 份独立副本 [%s]", src.id, len(ids), strings.Join(ids, ", "))
	return nil
}

func (r *replayer) applyForward(seq int, eid string, ev Event, app *AppliedEvent) error {
	f := ev.Forward
	if f == nil {
		return replayErr(eid, seq, string(KindForward), errors.New("forward spec is required"))
	}
	src, err := r.requireCopy(f.SourceRef, eid, seq, string(KindForward))
	if err != nil {
		return err
	}
	if len(f.Targets) == 0 {
		return replayErr(eid, seq, string(KindForward), errors.New("forward.targets must not be empty"))
	}
	ids := make([]string, 0, len(f.Targets))
	for _, t := range f.Targets {
		ref := strings.TrimSpace(t.Ref)
		if ref == "" {
			return replayErr(eid, seq, string(KindForward), errors.New("forward target ref is required"))
		}
		mailbox := NormalizeMailbox(t.Mailbox)
		if mailbox == "" {
			return replayErr(eid, seq, string(KindForward), fmt.Errorf("forward target %q mailbox is required", ref))
		}
		c := &copyState{
			ref:          ref,
			mailbox:      mailbox,
			parentRef:    src.ref,
			parentCopyID: src.id,
			born: Evidence{
				Kind: string(KindForward), EventID: eid, Seq: seq, Ref: ref,
				Detail: fmt.Sprintf("转投：父副本 %s（Ref=%s，邮箱=%s）转投至 %s；子副本只继承父副本在事件 %s 当时可见的信头与正文快照，不继承其打开/撤回状态",
					src.id, src.ref, src.mailbox, mailbox, eid),
			},
			birth:   cloneContent(src.content),
			content: cloneContent(src.content),
		}
		if err := r.register(c); err != nil {
			return replayErr(eid, seq, string(KindForward), err)
		}
		c.born.CopyID = c.id
		ids = append(ids, c.id)
	}
	app.CopyIDs = ids
	app.Message = fmt.Sprintf("转投：父副本 %s 生成 %d 份子副本 [%s]（快照继承）", src.id, len(ids), strings.Join(ids, ", "))
	return nil
}

// subtree 返回 root 及其在“同一投递分支”内当前已存在的后代副本（BFS）。
//
// 分支批注的传播边界由边的类型决定：
//   - 扩组（expand）是同一分支内的组扇出，成员仍属于该分支，批注沿扩组边继续传播；
//   - 转投（forward）产生独立的新分支，子副本在转投瞬间快照继承父副本可见内容，
//     此后父侧的批注/状态不得越过转投边流入子副本，因此遍历在转投边处截断。
func (r *replayer) subtree(root *copyState) []*copyState {
	seen := map[string]bool{root.ref: true}
	frontier := []*copyState{root}
	out := make([]*copyState, 0)
	for len(frontier) > 0 {
		cur := frontier[0]
		frontier = frontier[1:]
		out = append(out, cur)
		for _, c := range r.copies {
			if c.parentRef != "" && seen[c.parentRef] && !seen[c.ref] &&
				c.born.Kind == string(KindExpand) {
				seen[c.ref] = true
				frontier = append(frontier, c)
			}
		}
	}
	return out
}

func (r *replayer) applyAnnotate(seq int, eid string, ev Event, app *AppliedEvent) error {
	a := ev.Annotate
	if a == nil {
		return replayErr(eid, seq, string(KindAnnotate), errors.New("annotate spec is required"))
	}
	target, err := r.requireCopy(a.TargetRef, eid, seq, string(KindAnnotate))
	if err != nil {
		return err
	}
	ann := a.Annotation
	if strings.TrimSpace(ann.ID) == "" {
		return replayErr(eid, seq, string(KindAnnotate), errors.New("annotation.id is required"))
	}
	if strings.TrimSpace(ann.Text) == "" && ann.Header == nil {
		return replayErr(eid, seq, string(KindAnnotate), fmt.Errorf("annotation %q must provide text and/or header", ann.ID))
	}
	if ann.Header != nil && strings.TrimSpace(ann.Header.Key) == "" {
		return replayErr(eid, seq, string(KindAnnotate), fmt.Errorf("annotation %q header key is required", ann.ID))
	}

	affected := r.subtree(target)
	ids := make([]string, 0, len(affected))
	for _, c := range affected {
		if strings.TrimSpace(ann.Text) != "" {
			c.content.Paragraphs = append(c.content.Paragraphs, Paragraph{
				Text:         ann.Text,
				Kind:         ParaAnnotation,
				AnnotationID: ann.ID,
				EventID:      eid,
				Seq:          seq,
			})
		}
		if ann.Header != nil {
			c.content.Headers = append(c.content.Headers, Header{Key: strings.TrimSpace(ann.Header.Key), Value: ann.Header.Value})
		}
		c.lifecycle = append(c.lifecycle, Evidence{
			Kind: string(KindAnnotate), EventID: eid, Seq: seq, Ref: c.ref, CopyID: c.id,
			Detail: fmt.Sprintf("分支批注 %q 追加到该副本的可见内容（分支根 %s）", ann.ID, target.ref),
		})
		ids = append(ids, c.id)
	}
	app.CopyIDs = ids
	app.Message = fmt.Sprintf("分支批注 %q 作用于分支根 %s（%s）及其 %d 份现存副本 [%s]；之后新生的分支副本经快照继承",
		ann.ID, target.ref, target.id, len(affected), strings.Join(ids, ", "))
	return nil
}

func (r *replayer) applyOpen(seq int, eid string, ev Event, app *AppliedEvent) error {
	o := ev.Open
	if o == nil {
		return replayErr(eid, seq, string(KindOpen), errors.New("open spec is required"))
	}
	c, err := r.requireCopy(o.Ref, eid, seq, string(KindOpen))
	if err != nil {
		return err
	}
	rec := OpenRecord{EventID: eid, Seq: seq, At: o.At, Content: cloneContent(c.content)}
	c.opens = append(c.opens, rec)
	c.lifecycle = append(c.lifecycle, Evidence{
		Kind: string(KindOpen), EventID: eid, Seq: seq, Ref: c.ref, CopyID: c.id,
		Detail: fmt.Sprintf("副本 %s 被打开/展示，已封存打开瞬间的内容版本", c.id),
	})
	app.CopyIDs = []string{c.id}
	app.Message = fmt.Sprintf("副本 %s（Ref=%s）于事件 %s 被打开，展示版本快照已封存", c.id, c.ref, eid)
	return nil
}

func (r *replayer) applyRecall(seq int, eid string, ev Event, app *AppliedEvent) error {
	rc := ev.Recall
	if rc == nil {
		return replayErr(eid, seq, string(KindRecall), errors.New("recall spec is required"))
	}
	c, err := r.requireCopy(rc.Ref, eid, seq, string(KindRecall))
	if err != nil {
		return err
	}
	receiptID := strings.TrimSpace(rc.ReceiptID)
	if receiptID == "" {
		receiptID = fmt.Sprintf("RECALL-RCPT-%03d", seq)
	}
	outcome := RecallOutcome{
		EventID:   eid,
		Seq:       seq,
		At:        rc.At,
		ReceiptID: receiptID,
	}
	if len(c.opens) > 0 {
		first := c.opens[0]
		outcome.Effective = false
		outcome.Reason = "already-opened"
		app.Message = fmt.Sprintf(
			"撤回回执 %s：副本 %s 已在更早的打开事件 %s（seq %d）被展示，撤回不生效；已展示版本继续有效，兄弟副本不受影响",
			receiptID, c.id, first.EventID, first.Seq)
	} else {
		outcome.Effective = true
		outcome.Reason = "recalled-before-open"
		app.Message = fmt.Sprintf(
			"撤回回执 %s：副本 %s 在任何打开之前被撤回，撤回生效；该副本不再产生已展示版本，兄弟副本继续存在",
			receiptID, c.id)
	}
	c.recalls = append(c.recalls, outcome)
	if outcome.Effective {
		oc := c.recalls[len(c.recalls)-1]
		c.effective = &oc
	}
	c.lifecycle = append(c.lifecycle, Evidence{
		Kind: string(KindRecall), EventID: eid, Seq: seq, Ref: c.ref, CopyID: c.id,
		Detail: fmt.Sprintf("撤回回执 %s：effective=%v reason=%s%s",
			receiptID, outcome.Effective, outcome.Reason, recallReasonSuffix(rc.Reason)),
	})
	app.CopyIDs = []string{c.id}
	receipt := outcome
	app.Receipt = &receipt
	return nil
}

func recallReasonSuffix(reason string) string {
	if strings.TrimSpace(reason) == "" {
		return ""
	}
	return "；原因：" + reason
}

// openIsProven 判断一次打开是否能证明展示：若该副本存在更早的生效撤回，
// 则打开发生在撤回之后，不能证明通知被展示。
func openIsProven(c *copyState, op OpenRecord) bool {
	if c.effective != nil && c.effective.Seq < op.Seq {
		return false
	}
	return true
}

func recallAfter(c *copyState, seq int) *RecallOutcome {
	for i := range c.recalls {
		if c.recalls[i].Seq > seq {
			o := c.recalls[i]
			return &o
		}
	}
	return nil
}

func cloneEvidenceSlice(in []Evidence) []Evidence {
	if len(in) == 0 {
		return nil
	}
	out := make([]Evidence, len(in))
	copy(out, in)
	return out
}

func (r *replayer) buildReport() *Report {
	rep := &Report{
		Name:          r.sc.Name,
		NoticeSubject: r.sc.Notice.Subject,
		Cutoff:        r.cutoff,
		Events:        append([]AppliedEvent(nil), r.applied...),
		Ledgers:       make(map[string]*Ledger),
	}

	for _, c := range r.copies {
		view := CopyView{
			CopyID:          c.id,
			Ref:             c.ref,
			Mailbox:         c.mailbox,
			ParentRef:       c.parentRef,
			ParentCopyID:    c.parentCopyID,
			Born:            c.born,
			BirthContent:    cloneContent(c.birth),
			Content:         cloneContent(c.content),
			Opens:           make([]OpenRecord, 0, len(c.opens)),
			Recalls:         append([]RecallOutcome(nil), c.recalls...),
			EffectiveRecall: nil,
		}
		for _, op := range c.opens {
			op.Content = cloneContent(op.Content)
			view.Opens = append(view.Opens, op)
		}
		if c.effective != nil {
			oc := *c.effective
			view.EffectiveRecall = &oc
		}
		rep.Copies = append(rep.Copies, view)

		ledger := rep.Ledgers[c.mailbox]
		if ledger == nil {
			ledger = &Ledger{Mailbox: c.mailbox}
			rep.Ledgers[c.mailbox] = ledger
			rep.Mailboxes = append(rep.Mailboxes, c.mailbox)
		}

		proven := make([]OpenRecord, 0, len(c.opens))
		for _, op := range c.opens {
			if openIsProven(c, op) {
				proven = append(proven, op)
			}
		}

		if len(proven) > 0 {
			for _, op := range proven {
				snap := cloneContent(op.Content)
				dv := DisplayedVersion{
					CopyID:  c.id,
					Ref:     c.ref,
					Mailbox: c.mailbox,
					Open: OpenRecord{
						EventID: op.EventID, Seq: op.Seq, At: op.At,
						Content: cloneContent(op.Content),
					},
					Display: Render(snap, r.sc.Notice.BCC),
					Recall:  recallAfter(c, op.Seq),
					Basis:   r.displayBasis(c, op),
				}
				ledger.Displayed = append(ledger.Displayed, dv)
			}
			continue
		}

		av := ArrivedVersion{
			CopyID:  c.id,
			Ref:     c.ref,
			Mailbox: c.mailbox,
			Arrival: c.born,
			Content: cloneContent(c.birth),
			Display: Render(cloneContent(c.birth), r.sc.Notice.BCC),
			Trail:   cloneEvidenceSlice(c.lifecycle),
			Basis:   r.arrivalBasis(c),
		}
		if c.effective != nil {
			av.Status = ArrivalRecalled
			rc := *c.effective
			av.Recall = &rc
		} else {
			av.Status = ArrivalOnly
		}
		for _, op := range c.opens {
			if !openIsProven(c, op) {
				av.OpenAttempts = append(av.OpenAttempts, Evidence{
					Kind: string(KindOpen), EventID: op.EventID, Seq: op.Seq, Ref: c.ref, CopyID: c.id,
					Detail: "该打开发生在生效撤回之后，不能证明通知内容已被展示",
				})
			}
		}
		ledger.Arrived = append(ledger.Arrived, av)
	}

	sort.Strings(rep.Mailboxes)
	return rep
}

// contentAnnotationEvidence 提取某内容快照中所有批注段对应的依据证据。
func annotationEvidence(snap Content, ref, copyID string) []Evidence {
	out := make([]Evidence, 0)
	seen := map[string]bool{}
	for _, p := range snap.Paragraphs {
		if p.Kind != ParaAnnotation || p.EventID == "" {
			continue
		}
		key := p.EventID + "|" + p.AnnotationID
		if seen[key] {
			continue
		}
		seen[key] = true
		out = append(out, Evidence{
			Kind: string(KindAnnotate), EventID: p.EventID, Seq: p.Seq, Ref: ref, CopyID: copyID,
			Detail: fmt.Sprintf("展示/到达版本包含分支专属批注 %q", p.AnnotationID),
		})
	}
	return out
}

func inheritanceEvidence(c *copyState) *Evidence {
	if c.parentRef == "" {
		return nil
	}
	return &Evidence{
		Kind:    "inheritance",
		EventID: c.born.EventID,
		Seq:     c.born.Seq,
		Ref:     c.ref,
		CopyID:  c.id,
		Detail: fmt.Sprintf("副本由 %s 事件创建，仅快照继承父副本 %s 当时可见的信头与正文（父副本 Ref=%s）",
			c.born.Kind, c.parentCopyID, c.parentRef),
	}
}

func (r *replayer) displayBasis(c *copyState, op OpenRecord) []Evidence {
	basis := make([]Evidence, 0, len(c.content.Paragraphs)+4)
	basis = append(basis, c.born)
	if e := inheritanceEvidence(c); e != nil {
		basis = append(basis, *e)
	}
	basis = append(basis, annotationEvidence(op.Content, c.ref, c.id)...)
	basis = append(basis, Evidence{
		Kind: string(KindOpen), EventID: op.EventID, Seq: op.Seq, Ref: c.ref, CopyID: c.id,
		Detail: fmt.Sprintf("打开事件 %s 直接证明副本 %s 的该版本已在截止点前展示", op.EventID, c.id),
	})
	if rc := recallAfter(c, op.Seq); rc != nil {
		basis = append(basis, Evidence{
			Kind: string(KindRecall), EventID: rc.EventID, Seq: rc.Seq, Ref: c.ref, CopyID: c.id,
			Detail: fmt.Sprintf("撤回回执 %s 判定 %s：撤回晚于打开，不推翻已展示版本", rc.ReceiptID, rc.Reason),
		})
	}
	return basis
}

func (r *replayer) arrivalBasis(c *copyState) []Evidence {
	basis := make([]Evidence, 0, 6)
	basis = append(basis, c.born)
	if e := inheritanceEvidence(c); e != nil {
		basis = append(basis, *e)
	}
	// 到达快照中由父副本继承来的批注同样是到达版本的组成部分。
	basis = append(basis, annotationEvidence(c.birth, c.ref, c.id)...)
	if c.effective != nil {
		rc := *c.effective
		basis = append(basis, Evidence{
			Kind: string(KindRecall), EventID: rc.EventID, Seq: rc.Seq, Ref: c.ref, CopyID: c.id,
			Detail: fmt.Sprintf("撤回回执 %s 判定 %s：撤回在首次打开前生效，该副本仅能证明到达", rc.ReceiptID, rc.Reason),
		})
	}
	for _, op := range c.opens {
		if !openIsProven(c, op) {
			basis = append(basis, Evidence{
				Kind: string(KindOpen), EventID: op.EventID, Seq: op.Seq, Ref: c.ref, CopyID: c.id,
				Detail: "打开晚于生效撤回，不构成可证明的展示",
			})
		}
	}
	basis = append(basis, Evidence{
		Kind:    "classification",
		EventID: r.cutoff.EventID,
		Seq:     r.cutoff.Seq,
		Detail:  "截止重放前缀内没有可证明该副本已展示的打开记录，故归入“只证实到达”",
	})
	return basis
}
