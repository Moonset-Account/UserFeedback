package printercache

import (
	"encoding/base64"
	"fmt"
	"strconv"
	"strings"
)

// replay reconstructs all in-memory state from durable events and applies the
// restart safety reconciliation: references whose consumption is fully proven
// become pending-erasure, and generations with any unacked dispatched strip
// are placed in quarantine.
func (c *Cache) replay(events []Event) error {
	for _, ev := range events {
		switch ev.Type {
		case evDocRegistered:
			var d docRegisteredData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			doc := &docState{ID: d.DocID, Pages: make([][]byte, 0, len(d.Pages))}
			for _, p := range d.Pages {
				b, err := base64.StdEncoding.DecodeString(p.DataB64)
				if err != nil {
					return fmt.Errorf("decode page %d of %q: %w", p.Index, d.DocID, err)
				}
				doc.Pages = append(doc.Pages, b)
			}
			c.docs[d.DocID] = doc

		case evTaskStarted:
			var d taskStartedData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			if c.tasks[d.TaskID] == nil {
				c.tasks[d.TaskID] = &taskState{
					ID: d.TaskID, DocID: d.DocID, State: TaskRunning,
					Refs: map[int]*refState{},
				}
			}

		case evTaskCancelled:
			var d taskStateData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			if t := c.tasks[d.TaskID]; t != nil {
				t.State = TaskCancelled
			}

		case evTaskCompleted:
			var d taskStateData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			if t := c.tasks[d.TaskID]; t != nil {
				t.State = TaskCompleted
			}

		case evPageFetched:
			var d pageFetchedData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			slot := c.ensureSlotLocked(d.SlotID)
			slot.Generation = d.Generation
			slot.Size = d.Size
			slot.KeyDoc = d.DocID
			slot.KeyPage = d.DocPageNo
			if slot.State == "" {
				slot.State = SlotInUse
			}
			if doc := c.docs[d.DocID]; doc != nil && d.DocPageNo >= 0 && d.DocPageNo < len(doc.Pages) {
				slot.Data = append([]byte(nil), doc.Pages[d.DocPageNo]...)
			}
			task := c.tasks[d.TaskID]
			if task != nil {
				ref := &refState{
					TaskID: d.TaskID, PageNo: d.PageNo, DocID: d.DocID, DocPage: d.DocPageNo,
					Size: d.Size, SlotID: d.SlotID, Generation: d.Generation,
					State: RefCached,
				}
				task.Refs[d.PageNo] = ref
				slot.Refs[refKey(d.TaskID, d.PageNo)] = ref
			}
			c.bumpSlotSeqLocked(d.SlotID)

		case evStripDispatched:
			var d stripDispatchedData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			req := &requestState{
				ID: d.RequestID, TaskID: d.TaskID, PageNo: d.PageNo,
				Size: 0, SlotID: d.SlotID, Generation: d.Generation,
				Dispatched: normalizeRanges(d.Ranges),
			}
			if slot := c.slots[d.SlotID]; slot != nil {
				req.Size = slot.Size
				if slot.Requests == nil {
					slot.Requests = map[string]*requestState{}
				}
				slot.Requests[d.RequestID] = req
			}
			c.reqs[d.RequestID] = req
			if task := c.tasks[d.TaskID]; task != nil {
				if ref := task.Refs[d.PageNo]; ref != nil {
					ref.RequestIDs = append(ref.RequestIDs, d.RequestID)
					ref.State = RefDispatched
				}
			}
			c.bumpReqSeqLocked(d.RequestID)

		case evConsumptionAck:
			var d consumptionAckData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			req := c.reqs[d.RequestID]
			if req == nil {
				return fmt.Errorf("journal ack for unknown request %q (event %d)", d.RequestID, ev.Seq)
			}
			req.Acked = unionRanges(req.Acked, d.Ranges)

		case evPageReleased:
			var d pageReleasedData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			c.releasedPages[refKey(d.TaskID, d.PageNo)] = true

		case evBufferErased:
			var r ErasureReceipt
			if err := decodeData(ev, &r); err != nil {
				return err
			}
			rcpt := r
			c.receipts[rcpt.Key()] = &rcpt
			c.receiptOrder = append(c.receiptOrder, &rcpt)
			if slot := c.slots[rcpt.SlotID]; slot != nil && slot.Generation == rcpt.Generation {
				slot.State = SlotErased
				slot.LastReceipt = &rcpt
				slot.Data = nil
				slot.Quarantine = nil
				for _, ref := range slot.Refs {
					ref.State = RefErased
				}
			}

		case evSlotReused:
			var d slotReusedData
			if err := decodeData(ev, &d); err != nil {
				return err
			}
			slot := c.ensureSlotLocked(d.SlotID)
			slot.Generation = d.Generation
			slot.Size = d.Size
			slot.KeyDoc = d.DocID
			slot.KeyPage = d.DocPageNo
			slot.State = SlotInUse
			slot.Refs = map[string]*refState{}
			slot.Requests = map[string]*requestState{}
			slot.Quarantine = nil
			slot.LastReceipt = nil
			if doc := c.docs[d.DocID]; doc != nil && d.DocPageNo >= 0 && d.DocPageNo < len(doc.Pages) {
				slot.Data = append([]byte(nil), doc.Pages[d.DocPageNo]...)
			}
			c.bumpSlotSeqLocked(d.SlotID)

		default:
			// Forward-compatible: ignore event types this build does not know.
		}
	}
	c.reconcileRecoveryLocked()
	return nil
}

func (c *Cache) ensureSlotLocked(id string) *slotState {
	s := c.slots[id]
	if s == nil {
		s = &slotState{
			ID: id, State: SlotInUse,
			Refs:     map[string]*refState{},
			Requests: map[string]*requestState{},
		}
		c.slots[id] = s
		c.slotOrder = append(c.slotOrder, id)
	}
	if s.Refs == nil {
		s.Refs = map[string]*refState{}
	}
	if s.Requests == nil {
		s.Requests = map[string]*requestState{}
	}
	return s
}

func (c *Cache) bumpSlotSeqLocked(id string) {
	if n, ok := numericSuffix(id, "slot-"); ok && n > c.slotSeq {
		c.slotSeq = n
	}
}

func (c *Cache) bumpReqSeqLocked(id string) {
	if n, ok := numericSuffix(id, "req-"); ok && n > c.reqSeq {
		c.reqSeq = n
	}
}

func numericSuffix(id, prefix string) (int, bool) {
	if !strings.HasPrefix(id, prefix) {
		return 0, false
	}
	n, err := strconv.Atoi(strings.TrimPrefix(id, prefix))
	if err != nil || n <= 0 {
		return 0, false
	}
	return n, true
}

// reconcileRecoveryLocked derives reference and slot states from the replayed
// ledger. This is the restart safety boundary: anything whose consumption is
// not fully proven ends up quarantined.
func (c *Cache) reconcileRecoveryLocked() {
	for _, task := range c.tasks {
		for pageNo, ref := range task.Refs {
			if ref == nil || ref.State == RefErased {
				continue
			}
			var outstanding []Range
			allReqsKnown := len(ref.RequestIDs) > 0
			for _, rid := range ref.RequestIDs {
				req := c.reqs[rid]
				if req == nil {
					allReqsKnown = false
					continue
				}
				outstanding = append(outstanding, req.outstanding()...)
			}
			outstanding = normalizeRanges(outstanding)
			if len(outstanding) > 0 {
				ref.State = RefDispatched
				continue
			}
			key := refKey(task.ID, pageNo)
			switch {
			case c.releasedPages[key]:
				ref.State = RefPendingErase
			case allReqsKnown:
				// Every dispatched strip was acked: consumption is proven and
				// the reference is pending erasure even if the release record
				// was not flushed before the crash.
				ref.State = RefPendingErase
				c.releasedPages[key] = true
			case task.State != TaskRunning:
				// Terminal task and a page that was never dispatched: the
				// cancellation/completion released it.
				ref.State = RefPendingErase
				c.releasedPages[key] = true
			default:
				ref.State = RefCached
			}
		}
	}

	for _, id := range c.slotOrder {
		s := c.slots[id]
		if s == nil || s.State == SlotErased {
			continue
		}
		out := slotOutstandingLocked(s)
		if len(out) > 0 {
			// Unproven consumption after restart: isolate the strips and the
			// generation until a durable acknowledgement proves settlement.
			s.State = SlotQuarantined
			s.Quarantine = out
		} else if s.State == SlotQuarantined {
			s.State = SlotInUse
			s.Quarantine = nil
		}
	}
}
