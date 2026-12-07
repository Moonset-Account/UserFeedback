// Core bipartite-matching primitives used by the binding decider.
//
// A "batch view" is built by store.mjs and has the shape:
//   {
//     batch,
//     left:  [accountId, ...],          // non-deprecated accounts belonging to the batch
//     right: [subjectId, ...],          // all known signing subjects
//     adj:   Map(accountId -> subjectId[]),  // deterministic store order, deduped
//     recordIds: Map(edgeKey -> recordId[]), // records backing each edge
//   }
// edgeKey = `${accountId} ${subjectId}`

export function edgeKey(accountId, subjectId) {
  return `${accountId} ${subjectId}`;
}

// Kuhn's algorithm: maximum cardinality matching covering as many left
// vertices as possible. Returns Map(accountId -> subjectId).
// Deterministic: left vertices and neighbor lists are visited in given order.
export function maximumMatching(view) {
  const matchR = new Map(); // subject -> account

  function augment(start, seen) {
    for (const subject of view.adj.get(start) ?? []) {
      if (seen.has(subject)) continue;
      seen.add(subject);
      const holder = matchR.get(subject);
      if (holder === undefined || augment(holder, seen)) {
        matchR.set(subject, start);
        return true;
      }
    }
    return false;
  }

  for (const account of view.left) {
    augment(account, new Set());
  }

  const matching = new Map();
  for (const [subject, account] of matchR) {
    matching.set(account, subject);
  }
  return matching;
}

// Iterative Tarjan SCC over a directed graph given as adjacency lists.
// nodes: array of node ids; adj: Map(node -> node[]).
// Returns Map(node -> component id). Component ids are assigned in
// sink-first pop order (0 is the first finished component).
export function stronglyConnectedComponents(nodes, adj) {
  const indexOf = new Map();
  const lowlink = new Map();
  const onStack = new Set();
  const stack = [];
  const componentOf = new Map();
  let counter = 0;
  let componentCounter = 0;

  for (const root of nodes) {
    if (indexOf.has(root)) continue;

    // Iterative DFS frame: [node, next neighbor index]
    indexOf.set(root, counter);
    lowlink.set(root, counter);
    counter += 1;
    stack.push(root);
    onStack.add(root);
    const frames = [[root, 0]];

    while (frames.length > 0) {
      const frame = frames[frames.length - 1];
      const node = frame[0];
      const neighbors = adj.get(node) ?? [];

      if (frame[1] < neighbors.length) {
        const next = neighbors[frame[1]];
        frame[1] += 1;
        if (!indexOf.has(next)) {
          indexOf.set(next, counter);
          lowlink.set(next, counter);
          counter += 1;
          stack.push(next);
          onStack.add(next);
          frames.push([next, 0]);
        } else if (onStack.has(next)) {
          lowlink.set(node, Math.min(lowlink.get(node), indexOf.get(next)));
        }
      } else {
        if (lowlink.get(node) === indexOf.get(node)) {
          let member;
          do {
            member = stack.pop();
            onStack.delete(member);
            componentOf.set(member, componentCounter);
          } while (member !== node);
          componentCounter += 1;
        }
        frames.pop();
        if (frames.length > 0) {
          const parent = frames[frames.length - 1][0];
          lowlink.set(parent, Math.min(lowlink.get(parent), lowlink.get(node)));
        }
      }
    }
  }

  return componentOf;
}

// Dulmage–Mendelsohn style decomposition of a left-perfect matching.
//
// Build the residual graph on real vertices only:
//   - unmatched edges are oriented L -> R
//   - matched edges are oriented R -> L (each appears once, in this
//     direction only, so a matched edge never forms a trivial 2-cycle)
//
// A matched edge (L, R) is avoidable (absent from some left-perfect
// matching) exactly when at least one of the following holds:
//   1. L and R are in one strongly connected component: an alternating cycle
//      through (L, R) permits a flip;
//   2. L can reach a free (unmatched) right vertex in the residual graph:
//      the alternating path starts at L over an unmatched edge and ends at
//      an unassigned subject. This is computed with a reverse BFS from the
//      free subjects.
// Every other matched edge is forced, i.e. present in every covering
// assignment.
//
// Returns { componentOf, canReachFree, isForced(accountId, subjectId) }.
export function matchingDecomposition(view, matching) {
  const L = (id) => `L:${id}`;
  const R = (id) => `R:${id}`;

  const nodes = [];
  for (const id of view.left) nodes.push(L(id));
  for (const id of view.right) nodes.push(R(id));

  const adj = new Map(nodes.map((n) => [n, []]));
  const reverseAdj = new Map(nodes.map((n) => [n, []]));
  const addEdge = (u, v) => {
    adj.get(u).push(v);
    reverseAdj.get(v).push(u);
  };

  for (const [account, subject] of matching) {
    addEdge(R(subject), L(account)); // matched edge orientation only
  }
  for (const account of view.left) {
    for (const subject of view.adj.get(account) ?? []) {
      if (matching.get(account) === subject) continue;
      addEdge(L(account), R(subject)); // unmatched edge orientation
    }
  }

  const componentOf = stronglyConnectedComponents(nodes, adj);

  // Reverse BFS from free subjects marks every vertex that can reach one.
  // A marked left vertex has an alternating escape path to a free subject.
  const matchedRight = new Set(matching.values());
  const canReachFree = new Set();
  const queue = view.right
    .filter((id) => !matchedRight.has(id))
    .map((id) => R(id));
  for (const start of queue) canReachFree.add(start);

  while (queue.length > 0) {
    const node = queue.pop();
    for (const predecessor of reverseAdj.get(node) ?? []) {
      if (!canReachFree.has(predecessor)) {
        canReachFree.add(predecessor);
        queue.push(predecessor);
      }
    }
  }

  const isEdgeForced = (accountId, subjectId) => {
    const inAlternatingCycle =
      componentOf.get(L(accountId)) === componentOf.get(R(subjectId));
    const onAlternatingPath = canReachFree.has(L(accountId));
    return !inAlternatingCycle && !onAlternatingPath;
  };

  return { componentOf, canReachFree, isForced: isEdgeForced };
}

// Build a second, distinct left-perfect matching for an ambiguous batch.
//
// The decomposition guarantees that some matched edge is either on an
// alternating cycle or on an alternating path ending at a free subject. For
// every avoidable non-matched edge (a, s) we BFS the residual graph starting
// with L(a) -> R(s), looking for either:
//   - a return to L(a) (an alternating cycle through (a, s)), or
//   - a free right vertex (an alternating path starting with (a, s)).
// Flipping the edges along that walk (unmatched become matched and vice
// versa) yields a different left-perfect matching.
//
// Returns Map(accountId -> subjectId), different from `matching`.
export function alternativeMatching(view, matching, decomposition) {
  const L = (id) => `L:${id}`;
  const R = (id) => `R:${id}`;
  const matchedSubjectOf = new Map(matching);
  const matchedAccountOf = new Map([...matching].map(([a, s]) => [s, a]));

  const successors = (node) => {
    if (node.startsWith('L:')) {
      const account = node.slice(2);
      return (view.adj.get(account) ?? [])
        .filter((subject) => matchedSubjectOf.get(account) !== subject)
        .map((subject) => R(subject));
    }
    const subject = node.slice(2);
    const holder = matchedAccountOf.get(subject);
    return holder === undefined ? [] : [L(holder)];
  };

  // Rebind accounts along an alternating walk. The walk vertices alternate
  // L, R, L, R, ... and start at a left vertex. Each left vertex on the walk
  // is rematched to the right vertex that immediately follows it. For a
  // cycle the walk additionally returns to the starting left vertex, whose
  // new subject is the opening edge (firstStep).
  const rebindAlongWalk = (orderedVertices, cycleStartSubject) => {
    const next = new Map(matching);
    for (let i = 0; i + 1 < orderedVertices.length; i += 2) {
      const leftNode = orderedVertices[i];
      const rightNode = orderedVertices[i + 1];
      if (!leftNode.startsWith('L:') || !rightNode.startsWith('R:')) {
        throw new Error('alternativeMatching: malformed alternating walk');
      }
      next.set(leftNode.slice(2), rightNode.slice(2));
    }
    if (cycleStartSubject !== null) {
      next.set(orderedVertices[0].slice(2), cycleStartSubject);
    }
    return next;
  };

  for (const account of view.left) {
    for (const subject of view.adj.get(account) ?? []) {
      if (matchedSubjectOf.get(account) === subject) continue;
      if (decomposition.isForced(account, subject)) continue;

      const start = L(account);
      const firstStep = R(subject);
      const parent = new Map([[firstStep, start]]);
      const queue = [firstStep];
      let endpoint = null;
      let closesCycle = false;

      while (queue.length > 0 && endpoint === null) {
        const node = queue.shift();

        if (node.startsWith('R:') && !matchedAccountOf.has(node.slice(2))) {
          endpoint = node; // alternating path ending at a free subject
          break;
        }
        for (const nextNode of successors(node)) {
          if (nextNode === start) {
            endpoint = node; // predecessor of the closing edge
            closesCycle = true;
            break;
          }
          if (!parent.has(nextNode)) {
            parent.set(nextNode, node);
            queue.push(nextNode);
          }
        }
      }

      if (endpoint === null) continue;

      // Reconstruct the vertex sequence start ... endpoint by parent chain.
      const reversed = [];
      let cursor = endpoint;
      while (cursor !== start) {
        reversed.push(cursor);
        cursor = parent.get(cursor);
        if (cursor === undefined) {
          throw new Error('alternativeMatching: broken predecessor chain');
        }
      }
      reversed.push(start);
      const orderedVertices = reversed.reverse();

      const candidate = closesCycle
        ? rebindAlongWalk(orderedVertices, subject)
        : rebindAlongWalk(orderedVertices, null);

      if ([...candidate].some(([a, s]) => matchedSubjectOf.get(a) !== s)) {
        return candidate;
      }
    }
  }

  throw new Error('alternativeMatching: batch is not ambiguous');
}
