// Exactness tests for the ordered bitset reachability solver.
//
// The oracle is a straightforward per-source DFS with a visited set.  It is
// intentionally simple and is used only on small or adversarial graphs.

#include "n07_reach.hpp"

#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <random>
#include <string>
#include <vector>

namespace {

using n07::Count;

std::vector<Count> brute_force_reachability(
    const std::vector<std::vector<int>>& links) {
    const int n = static_cast<int>(links.size());
    std::vector<Count> expected(static_cast<std::size_t>(n), 0);

    for (int source = 0; source < n; ++source) {
        std::vector<char> seen(static_cast<std::size_t>(n), 0);
        std::vector<int> stack;
        stack.reserve(static_cast<std::size_t>(n) * 2);

        for (int dependency : links[static_cast<std::size_t>(source)]) {
            stack.push_back(dependency);
        }

        while (!stack.empty()) {
            const int node = stack.back();
            stack.pop_back();
            if (node < 0 || node >= n || seen[static_cast<std::size_t>(node)]) {
                continue;
            }
            seen[static_cast<std::size_t>(node)] = 1;
            ++expected[static_cast<std::size_t>(source)];
            for (int next : links[static_cast<std::size_t>(node)]) {
                stack.push_back(next);
            }
        }
    }
    return expected;
}

void check_graph(const std::vector<std::vector<int>>& graph,
                 const std::string& name, bool verbose = false) {
    const std::vector<Count> actual =
        n07::count_reachable_by_earlier_ids(graph);
    const std::vector<Count> expected = brute_force_reachability(graph);

    if (actual.size() != expected.size()) {
        std::cerr << "[FAIL] " << name << ": result size " << actual.size()
                  << " != oracle size " << expected.size() << '\n';
        std::exit(1);
    }
    for (std::size_t i = 0; i < expected.size(); ++i) {
        if (actual[i] != expected[i]) {
            std::cerr << "[FAIL] " << name << ": node " << i
                      << " got " << actual[i] << ", expected "
                      << expected[i] << '\n';
            std::exit(1);
        }
    }
    if (verbose) {
        std::cout << "[PASS] " << name << " (" << graph.size() << " nodes)\n";
    }
}

}  // namespace

int main() {
    // Boundary: no nodes.
    check_graph({}, "empty graph");

    // Boundary: one isolated node; itself must not be counted.
    check_graph(std::vector<std::vector<int>>{{}}, "single isolated node");

    // Boundary: one direct dependency.
    check_graph(std::vector<std::vector<int>>{{}, {0}}, "single edge");

    // A chain reaches every earlier node exactly once.
    check_graph(
        std::vector<std::vector<int>>{
            {}, {0}, {1}, {2}, {3, 3}, {4, 4, 4}},
        "chain with repeated edge lists");

    // Repeated direct dependencies and repeated convergence through diamonds.
    check_graph(
        std::vector<std::vector<int>>{
            {},
            {0, 0, 0},
            {0, 1, 1},
            {1, 2, 2, 0},
            {2, 3, 3, 0, 1},
            {4, 4, 2, 2, 3}},
        "duplicates and overlapping diamonds");

    // Every node has an empty dependency list.
    check_graph(std::vector<std::vector<int>>(37), "all isolated");

    // Random small ordered DAGs, including many duplicate edges.
    std::mt19937 rng(20261212u);
    constexpr int random_cases = 3000;
    constexpr int targeted_cases = 6;
    for (int tc = 0; tc < random_cases; ++tc) {
        const int n = 1 + static_cast<int>(rng() % 120);
        std::vector<std::vector<int>> graph(static_cast<std::size_t>(n));
        for (int i = 1; i < n; ++i) {
            const int degree = static_cast<int>(rng() % 18);
            graph[static_cast<std::size_t>(i)].reserve(
                static_cast<std::size_t>(degree));
            for (int j = 0; j < degree; ++j) {
                graph[static_cast<std::size_t>(i)].push_back(
                    static_cast<int>(rng() % static_cast<std::uint32_t>(i)));
            }
        }
        check_graph(graph, "random ordered DAG " + std::to_string(tc));
    }

    std::cout << "[OK] all " << random_cases + targeted_cases
              << " targeted/random reachability tests passed\n";
    return 0;
}
