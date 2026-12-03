// <copyright file="FailureAnalysisRunner.cs" company="Microsoft">
// Copyright (c) Microsoft. All rights reserved.
// </copyright>

namespace MetaOptimize.Cli
{
    using System.Diagnostics;
    using Google.OrTools.LinearSolver;
    using Gurobi;
    using MetaOptimize.FailureAnalysis;
    using ZenLib;
    using ZenLib.ModelChecking;

    /// <summary>
    /// Runner for network failure analysis adversarial optimization.
    /// Finds failure scenarios that maximize the gap between normal and degraded network performance.
    /// </summary>
    /// <remarks>
    /// Analyzes network resilience by finding worst-case link failure combinations.
    /// Compares optimal routing under normal conditions against routing under failure scenarios,
    /// identifying vulnerabilities where failures cause significant throughput degradation.
    ///
    /// Supports configurable failure probability thresholds and multiple simultaneous failures.
    /// </remarks>
    public static class FailureAnalysisRunner
    {
        /// <summary>
        /// Runs failure analysis adversarial optimization.
        /// Dispatches to the appropriate solver-specific implementation.
        /// </summary>
        /// <param name="opts">Command-line options containing failure analysis parameters.</param>
        /// <exception cref="Exception">Thrown when an unsupported solver is specified.</exception>
        public static void Run(CliOptions opts)
        {
            switch (opts.SolverChoice)
            {
                case SolverChoice.OrTools:
                    FailureAnalysisRunnerImpl<Variable, Solver>.CreateSolver = () => new ORToolsSolver();
                    FailureAnalysisRunnerImpl<Variable, Solver>.Run(opts);
                    break;
                case SolverChoice.Gurobi:
                    FailureAnalysisRunnerImpl<GRBVar, GRBModel>.CreateSolver =
                        () => new GurobiSOS(verbose: Convert.ToInt32(opts.Verbose), timeout: opts.Timeout, numThreads: opts.NumGurobiThreads);
                    FailureAnalysisRunnerImpl<GRBVar, GRBModel>.Run(opts);
                    break;
                case SolverChoice.Zen:
                    FailureAnalysisRunnerImpl<Zen<Real>, ZenSolution>.CreateSolver =
                        () => new SolverZen();
                    FailureAnalysisRunnerImpl<Zen<Real>, ZenSolution>.Run(opts);
                    break;
                default:
                    throw new Exception($"Unsupported solver: {opts.SolverChoice}. Valid options: OrTools, Gurobi, Zen");
            }
        }
    }

    /// <summary>
    /// Generic implementation of failure analysis adversarial optimization.
    /// </summary>
    /// <typeparam name="TVar">Solver variable type (GRBVar or Zen).</typeparam>
    /// <typeparam name="TSolution">Solver solution type (GRBModel or ZenSolution).</typeparam>
    /// <remarks>
    /// Uses bilevel optimization to find:
    /// 1. Outer level: Failure scenario (which links fail)
    /// 2. Inner level: Optimal routing under that failure scenario
    ///
    /// The gap represents how much throughput is lost due to the failure.
    /// </remarks>
    internal sealed class FailureAnalysisRunnerImpl<TVar, TSolution>
    {
        /// <summary>
        /// Factory function to create solver instances.
        /// Set by the dispatcher before calling Run().
        /// </summary>
        internal static Func<ISolver<TVar, TSolution>> CreateSolver = null;

        /// <summary>
        /// Creates a default 4-node diamond topology for testing.
        /// </summary>
        /// <returns>A simple test topology with nodes a, b, c, d.</returns>
        /// <remarks>
        /// Topology structure:
        ///      a
        ///     /|\
        ///    / | \
        ///   b--+--c
        ///    \ | /
        ///     \|/
        ///      d
        ///
        /// Link capacities vary to create interesting failure scenarios.
        /// </remarks>
        private static Topology CreateDefaultFailureTopology()
        {
            var topology = new Topology();
            topology.AddNode("a");
            topology.AddNode("b");
            topology.AddNode("c");
            topology.AddNode("d");
            topology.AddEdge("a", "b", capacity: 10);
            topology.AddEdge("a", "c", capacity: 10);
            topology.AddEdge("b", "d", capacity: 10);
            topology.AddEdge("c", "d", capacity: 10);
            topology.AddEdge("a", "d", capacity: 5);  // Direct path with lower capacity
            topology.AddEdge("b", "c", capacity: 3);  // Cross-link with lowest capacity
            return topology;
        }

        /// <summary>
        /// Runs failure analysis adversarial optimization.
        /// </summary>
        /// <param name="opts">Command-line options containing failure analysis parameters.</param>
        /// <remarks>
        /// Key parameters from opts:
        /// - UseDefaultTopology: Use built-in test topology or load from file
        /// - MaxNumFailures: Maximum simultaneous link failures to consider
        /// - NumExtraPaths: Additional paths for rerouting under failures
        /// - FailureProbThreshold: Minimum probability for considering a failure
        /// - InnerEncoding: KKT or PrimalDual for inner optimization
        /// - DemandList: Quantized demand levels for optimization.
        /// </remarks>
        internal static void Run(CliOptions opts)
        {
            Console.WriteLine($"Max Failures: {opts.MaxNumFailures}, Extra Paths: {opts.NumExtraPaths}");
            Console.WriteLine($"Failure Prob Threshold: {opts.FailureProbThreshold}");

            // Load or create topology
            Topology topology;
            List<Topology> clusters = null;
            if (opts.UseDefaultTopology)
            {
                topology = CreateDefaultFailureTopology();
                Console.WriteLine("Using default test topology");
            }
            else
            {
                (topology, clusters) = CliUtils.getTopology(
                opts.TopologyFile,
                opts.PathFile,
                opts.DownScaleFactor,
                opts.EnableClustering,
                opts.NumClusters,
                opts.ClusterDir,
                opts.Verbose);
                Console.WriteLine($"Loaded topology from: {opts.TopologyFile}");
            }

            if (!opts.UseDefaultTopology)
            {
                RunExperiment(opts, topology, clusters);
                return;
            }

            // Default demand matrix for test topology
            var demands = new Dictionary<(string, string), double>
            {
                { ("a", "d"), 10 },
                { ("b", "d"), 5 },
                { ("a", "c"), 5 },
                { ("c", "d"), 0 },
                { ("a", "b"), 0 },
                { ("b", "c"), 0 },
            };

            // Parse demand quantization levels
            var demandSet = new HashSet<double>(opts.DemandList.Split(',').Select(double.Parse));
            var demandList = new GenericList(demandSet);

            // Link failure probabilities for test topology
            var probs = new Dictionary<(string, string), double>
            {
                { ("a", "d"), 0.3 },  // Direct link has highest failure probability
                { ("b", "d"), 0.2 },
                { ("a", "c"), 0 },
                { ("a", "b"), 0 },
                { ("c", "d"), 0 },
                { ("b", "c"), 0 },
            };

            var solver = CreateSolver();

            var timer = Stopwatch.StartNew();

            // Create encoders for normal and failure scenarios
            var optimalEncoder = new TEMaxFlowOptimalEncoder<TVar, TSolution>(solver, maxNumPaths: 2);
            var failureEncoder = new FailureAnalysisEncoder<TVar, TSolution>(solver, maxNumPathTotal: 2);
            var adversarialGenerator = new FailureAnalysisAdversarialGenerator<TVar, TSolution>(
                topology, maxNumPaths: 2);

            // Find worst-case failure scenario
            var (optimalSol, failureSol) = adversarialGenerator.MaximizeOptimalityGap(
                optimalEncoder, failureEncoder,
                innerEncoding: opts.InnerEncoding,
                constrainedDemands: demands,
                maxNumFailures: opts.MaxNumFailures,
                demandList: demandList,
                numExtraPaths: opts.NumExtraPaths,
                lagFailureProbabilities: probs,
                failureProbThreshold: opts.FailureProbThreshold);

            timer.Stop();

            // Display results
            Console.WriteLine("\n" + new string('=', 60));
            Console.WriteLine("RESULTS:");
            Console.WriteLine($"Optimal objective (no failures): {optimalSol.MaxObjective}");
            Console.WriteLine($"Failure scenario objective: {failureSol.MaxObjective}");
            Console.WriteLine($"Gap (throughput loss): {optimalSol.MaxObjective - failureSol.MaxObjective}");
            Console.WriteLine($"Time: {timer.ElapsedMilliseconds}ms");
            Console.WriteLine(new string('=', 60));

            // Verbose output: full solution details
            if (opts.Verbose)
            {
                Console.WriteLine("\nOptimal Solution (no failures):");
                Console.WriteLine(Newtonsoft.Json.JsonConvert.SerializeObject(
                    optimalSol, Newtonsoft.Json.Formatting.Indented));
                Console.WriteLine("\nFailure Scenario Solution:");
                Console.WriteLine(Newtonsoft.Json.JsonConvert.SerializeObject(
                    failureSol, Newtonsoft.Json.Formatting.Indented));
            }
        }
        // Reuse the released encoders; do not embed any published result values.
        private static void RunExperiment(CliOptions opts, Topology topology, List<Topology> clusters)
        {
            if (opts.SolverChoice != SolverChoice.Gurobi || opts.InnerEncoding != InnerRewriteMethodChoice.KKT)
                throw new ArgumentException("The reproduction driver requires Gurobi and continuous KKT demands.");
            if (opts.Paths < 1 || opts.NumExtraPaths < 0 || opts.DemandUB <= 0)
                throw new ArgumentException("Specify positive paths and demandub; numExtraPaths must be nonnegative.");
            var edges = topology.GetAllEdges().ToArray();

            // Optional routing-equivalence validation.
            var pathAudit = Environment.GetEnvironmentVariable("RAHA_PATH_AUDIT");

            if (!string.IsNullOrWhiteSpace(pathAudit))
            {
                var pairs = topology.GetNodePairs().ToArray();
                var requested = new HashSet<string>
                {
                    "102:180", "104:180",
                    "121:61", "124:122",
                    "125:124", "126:124",
                    "136:139", "136:174",
                };

                int k = opts.Paths + opts.NumExtraPaths;

                Dictionary<(string, string), string[][]> paths;

                if (pathAudit == "full")
                {
                    paths = topology.ComputePaths(
                        PathType.KSP, null, k,
                        opts.NumProcesses, false);

                    if (paths.Count != pairs.Length)
                        throw new Exception("Incomplete all-pairs routing.");
                }
                else if (pathAudit == "restricted")
                {
                    paths = pairs
                        .Where(pair => requested.Contains(
                            pair.Item1 + ":" + pair.Item2))
                        .ToDictionary(pair => pair,
                            pair => topology.ShortestKPaths(
                                k, pair.Item1, pair.Item2));
                }
                else
                {
                    throw new ArgumentException("Invalid path audit mode.");
                }

                var audit = paths
                    .Where(entry => requested.Contains(
                        entry.Key.Item1 + ":" + entry.Key.Item2))
                    .ToDictionary(
                        entry => entry.Key.Item1 + ":" + entry.Key.Item2,
                        entry => entry.Value);

                if (audit.Count != requested.Count)
                    throw new Exception("Missing witness paths.");

                Directory.CreateDirectory("results");

                var output = $"results/paths-{pathAudit}.json";

                File.WriteAllText(output,
                    Newtonsoft.Json.JsonConvert.SerializeObject(
                        audit, Newtonsoft.Json.Formatting.Indented));

                Console.WriteLine($"PATH AUDIT: {audit.Count} pairs -> {output}");
                return;
            }

            Dictionary<(string, string), double> probabilities = null;
            if (!string.IsNullOrWhiteSpace(opts.FailureProbabilityFile))
            {
                probabilities = new Dictionary<(string, string), double>();
                foreach (var line in File.ReadLines(opts.FailureProbabilityFile).Skip(1))
                {
                    if (string.IsNullOrWhiteSpace(line))
                    {
                        continue;
                    }
                    var columns = line.Split(',');
                    if (columns.Length != 3)
                    {
                        throw new ArgumentException("Expected source,target,probability CSV.");
                    }
                    probabilities.Add((columns[0].Trim(), columns[1].Trim()),
                        double.Parse(columns[2], System.Globalization.CultureInfo.InvariantCulture));
                }
            }
            else if (opts.UniformFailureProbability >= 0)
                probabilities = edges.ToDictionary(e => (e.Source, e.Target), e => opts.UniformFailureProbability);
            if (probabilities != null && (probabilities.Count != edges.Length ||
                edges.Any(e => !probabilities.ContainsKey((e.Source, e.Target))) ||
                probabilities.Values.Any(p => !double.IsFinite(p) || p <= 0 || p >= 1)))
                throw new ArgumentException("Supply exactly one probability strictly between 0 and 1 for every LAG.");
            var failureThreshold = opts.FailureProbThreshold > 0 ? opts.FailureProbThreshold : -1;
            var scenarioThreshold = opts.ScenarioProbThreshold > 0 ? opts.ScenarioProbThreshold : -1;
            if (failureThreshold > 1 || scenarioThreshold > 1 || (failureThreshold > 0 && scenarioThreshold > 0))
                throw new ArgumentException("Select at most one probability threshold, no greater than 1.");
            if ((failureThreshold > 0 || scenarioThreshold > 0) && probabilities == null)
                throw new ArgumentException("Provide a probability file or explicitly specify a synthetic uniform probability.");
            if (scenarioThreshold > 0 && probabilities.Values.Sum(p => Math.Log(Math.Max(p, 1 - p))) < Math.Log(scenarioThreshold) - 1e-9)
                throw new ArgumentException("No complete failure scenario can satisfy the requested scenario probability threshold.");
            var timer = Stopwatch.StartNew();
            var solver = CreateSolver();
            var optimal = new TEMaxFlowOptimalEncoder<TVar, TSolution>(solver, maxNumPaths: opts.Paths);
            var failed = new FailureAnalysisEncoder<TVar, TSolution>(solver, maxNumPathTotal: opts.Paths + opts.NumExtraPaths);
            var generator = new FailureAnalysisAdversarialGenerator<TVar, TSolution>(topology, opts.Paths, opts.NumProcesses);
            Console.WriteLine($"Experiment: nodes={topology.GetAllNodes().Count()} edges={edges.Length} pairs={(long)topology.GetAllNodes().Count() * (topology.GetAllNodes().Count() - 1)} primary={opts.Paths} backup={opts.NumExtraPaths} clusters={(opts.EnableClustering ? clusters.Count : 0)} demandUB={opts.DemandUB}");
            var witnessPairs = Environment.GetEnvironmentVariable("RAHA_WITNESS_PAIRS");
            var witnessFile = Environment.GetEnvironmentVariable("RAHA_WITNESS_FILE");
            Dictionary<(string, string), string[][]> selectedPaths = null;
            if (!string.IsNullOrWhiteSpace(witnessPairs) || !string.IsNullOrWhiteSpace(witnessFile))
            {
                if (opts.EnableClustering)
                {
                    throw new ArgumentException("Disable clustering for restricted-demand experiments.");
                }

                if (!string.IsNullOrWhiteSpace(witnessPairs) && !string.IsNullOrWhiteSpace(witnessFile))
                {
                    throw new ArgumentException("Specify only one candidate input.");
                }

                var requested = !string.IsNullOrWhiteSpace(witnessFile)
                    ? Newtonsoft.Json.JsonConvert.DeserializeObject<string[][]>(File.ReadAllText(witnessFile))
                    : witnessPairs.Split(',').Select(pair => pair.Split(':')).ToArray();
                var nodeIds = topology.GetAllNodes().ToHashSet();
                if (requested == null || requested.Length == 0 || requested.Any(pair => pair == null || pair.Length != 2 ||
                    pair[0] == pair[1] || !nodeIds.Contains(pair[0]) || !nodeIds.Contains(pair[1])))
                {
                    throw new ArgumentException("Invalid candidate demand pairs.");
                }

                selectedPaths = requested.Select(pair => (pair[0], pair[1])).Distinct()
                    .ToDictionary(pair => pair, pair => topology.ShortestKPaths(
                        opts.Paths + opts.NumExtraPaths, pair.Item1, pair.Item2));
                if (selectedPaths.Count != requested.Length)
                {
                    throw new ArgumentException("Duplicate candidate demand pairs.");
                }

                var resultPaths = Environment.GetEnvironmentVariable("RAHA_RESULT_PATHS");
                if (!string.IsNullOrWhiteSpace(resultPaths))
                {
                    var exportedPaths = selectedPaths.Select(entry => new
                    {
                        source = entry.Key.Item1,
                        target = entry.Key.Item2,
                        paths = entry.Value,
                    }).ToArray();
                    File.WriteAllText(resultPaths, Newtonsoft.Json.JsonConvert.SerializeObject(exportedPaths, Newtonsoft.Json.Formatting.Indented));
                }

                Console.WriteLine($"Restricted experiment: {selectedPaths.Count} active demand pairs");
            }

            var (healthy, unhealthy) = opts.EnableClustering
                ? generator.MaximizeOptimalityGapWithClustering(clusters, optimal, failed,
                    demandUB: opts.DemandUB, innerEncoding: opts.InnerEncoding, numExtraPaths: opts.NumExtraPaths,
                    maxNumFailures: opts.MaxNumFailures, lagFailureProbabilities: probabilities,
                    failureProbThreshold: failureThreshold, scenarioProbThreshold: scenarioThreshold)
                : generator.MaximizeOptimalityGap(optimal, failed,
                    selectedPaths: selectedPaths,
                    pathType: selectedPaths == null ? PathType.KSP : PathType.Predetermined,
                    demandUB: opts.DemandUB, innerEncoding: opts.InnerEncoding, numExtraPaths: opts.NumExtraPaths,
                    maxNumFailures: opts.MaxNumFailures, lagFailureProbabilities: probabilities,
                    failureProbThreshold: failureThreshold, scenarioProbThreshold: scenarioThreshold);
            timer.Stop();
            var mean = edges.Average(e => e.Capacity);
            var gap = healthy.MaxObjective - unhealthy.MaxObjective;
            var failedEdges = unhealthy.LagStatus.Where(e => e.Value < 1e-5).Select(e => new { source = e.Key.Source, target = e.Key.Target }).ToArray();
            var grb = ((GurobiSOS)(object)solver).GetModel();
            var result = new {
                nodes = topology.GetAllNodes().Count(), edges = edges.Length, primary = opts.Paths,
                backup = opts.NumExtraPaths, clusters = opts.EnableClustering ? clusters.Count : 0,
                maxFailures = opts.MaxNumFailures, demandUB = opts.DemandUB,
                failureThreshold, scenarioThreshold, probabilityFile = opts.FailureProbabilityFile,
                uniformProbability = opts.UniformFailureProbability, meanCapacity = mean,
                healthy = healthy.MaxObjective, unhealthy = unhealthy.MaxObjective, degradation = gap / mean,
                elapsedSeconds = timer.Elapsed.TotalSeconds, finalSolverStatus = grb.Status,
                finalObjectiveBound = grb.ObjBound, finalMipGap = grb.MIPGap,
                failedEdges, demands = healthy.Demands.Where(d => d.Value > 1e-7).Select(d => new { source = d.Key.Item1, target = d.Key.Item2, value = d.Value }).ToArray(),
            };
            Console.WriteLine($"RESULT: healthy={healthy.MaxObjective} failed={unhealthy.MaxObjective} degradation={gap / mean} failures={failedEdges.Length} status={grb.Status} time={timer.Elapsed.TotalSeconds:F2}s");
            if (!string.IsNullOrWhiteSpace(opts.ResultFile))
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(opts.ResultFile)));
                File.WriteAllText(opts.ResultFile, Newtonsoft.Json.JsonConvert.SerializeObject(result, Newtonsoft.Json.Formatting.Indented));
            }
        }
    }
}