namespace MetaOptimize.Test
{
    using System;
    using System.Collections.Generic;
    using Gurobi;
    using Microsoft.VisualStudio.TestTools.UnitTesting;

    /// <summary>
    /// Controlled construction-only KKT microbenchmark.
    /// </summary>
    [TestClass]
    public class RahaKktBenchmarkTests
    {
        /// <summary>
        /// Builds sparse linear programs at increasing sizes without optimizing them.
        /// </summary>
        [TestMethod]
        [TestCategory("Performance")]
        public void MeasureStationarityConstruction()
        {
            foreach (int n in new[] { 50, 250, 1000, 3000 })
            {
                int repetitions = n == 50 ? 1 : 3;
                for (int trial = 0; trial < repetitions; trial++)
                {
                    var solver = new GurobiSOS();
                    try
                    {
                        var variables = new List<GRBVar>();
                        var objective = new Polynomial<GRBVar>();
                        for (int i = 0; i < n; i++)
                        {
                            var variable = solver.CreateVariable("x_" + i);
                            variables.Add(variable);
                            objective.Add(new Term<GRBVar>(1, variable));
                        }

                        var encoder = new KKTRewriteGenerator<GRBVar, GRBModel>(
                            solver, new HashSet<GRBVar>(variables), new HashSet<GRBVar>());
                        foreach (var variable in variables)
                        {
                            encoder.AddLeqZeroConstraint(new Polynomial<GRBVar>(new Term<GRBVar>(-1, variable)));
                            encoder.AddLeqZeroConstraint(new Polynomial<GRBVar>(new Term<GRBVar>(1, variable), new Term<GRBVar>(-1)));
                        }

                        for (int i = 0; i < n; i += 2)
                        {
                            encoder.AddEqZeroConstraint(new Polynomial<GRBVar>(
                                new Term<GRBVar>(1, variables[i]), new Term<GRBVar>(1, variables[i + 1]), new Term<GRBVar>(-1)));
                        }

                        Console.WriteLine($"KKT_TRIAL n={n} trial={trial + 1}");
                        encoder.AddMaximizationConstraints(objective);
                        var model = solver.GetModel();
                        model.Update();
                        Console.WriteLine($"KKT_DIMENSIONS n={n} vars={model.NumVars} rows={model.NumConstrs} sos={model.NumSOS}");
                        Assert.IsTrue(model.NumConstrs > 0);
                    }
                    finally
                    {
                        solver.Delete();
                    }
                }
            }
        }
    }
}
