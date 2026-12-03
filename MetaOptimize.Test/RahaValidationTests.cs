namespace MetaOptimize.Test
{
    using System.Collections.Generic;
    using Gurobi;
    using Microsoft.VisualStudio.TestTools.UnitTesting;

    /// <summary>
    /// Regression tests for Raha implementation correctness.
    /// </summary>
    [TestClass]
    public class RahaValidationTests
    {
        /// <summary>
        /// Verifies that appending polynomials preserves correct derivatives.
        /// </summary>
        [TestMethod]
        public void PolynomialAppendPreservesDerivative()
        {
            var p = new Polynomial<string>(
                new Term<string>(2, "x"));

            p.Add(new Polynomial<string>(
                new Term<string>(3, "x"),
                new Term<string>(4, "y")));

            Assert.AreEqual(5.0, p.Derivative("x"), 1e-8);
            Assert.AreEqual(4.0, p.Derivative("y"), 1e-8);

            p.Add(new Term<string>(-5, "x"));

            Assert.AreEqual(0.0, p.Derivative("x"), 1e-8);
            Assert.AreEqual(0.0, p.Derivative("z"), 1e-8);
        }

        /// <summary>
        /// Verifies KKT optimality with constant variables and repeated terms.
        /// </summary>
        [TestMethod]
        public void SparseKktWithConstantAndRepeatedTerms()
        {
            var solver = new GurobiSOS();

            var x = solver.CreateVariable("x");
            var y = solver.CreateVariable("y");
            var b = solver.CreateVariable("b");

            var encoder = new KKTRewriteGenerator<GRBVar, GRBModel>(
                solver,
                new HashSet<GRBVar> { x, y, b },
                new HashSet<GRBVar> { b });

            // Outer parameter b = 4.
            solver.AddEqZeroConstraint(
                new Polynomial<GRBVar>(
                    new Term<GRBVar>(1, b),
                    new Term<GRBVar>(-4)));

            // x + y <= b, with repeated x coefficients.
            var capacity = new Polynomial<GRBVar>(
                new Term<GRBVar>(0.5, x),
                new Term<GRBVar>(0.5, x),
                new Term<GRBVar>(-1, b));

            capacity.Add(new Polynomial<GRBVar>(
                new Term<GRBVar>(1, y)));

            encoder.AddLeqZeroConstraint(capacity);

            // 0 <= x <= 2.
            encoder.AddLeqZeroConstraint(
                new Polynomial<GRBVar>(
                    new Term<GRBVar>(-1, x)));

            encoder.AddLeqZeroConstraint(
                new Polynomial<GRBVar>(
                    new Term<GRBVar>(1, x),
                    new Term<GRBVar>(-2)));

            // 0 <= y <= 3.
            encoder.AddLeqZeroConstraint(
                new Polynomial<GRBVar>(
                    new Term<GRBVar>(-1, y)));

            encoder.AddLeqZeroConstraint(
                new Polynomial<GRBVar>(
                    new Term<GRBVar>(1, y),
                    new Term<GRBVar>(-3)));

            // Inner problem: maximize x + 1.5y.
            encoder.AddMaximizationConstraints(
                new Polynomial<GRBVar>(
                    new Term<GRBVar>(1, x),
                    new Term<GRBVar>(1.5, y)));

            // Outer problem tries to minimize the inner objective.
            var solution = solver.Maximize(
                new Polynomial<GRBVar>(
                    new Term<GRBVar>(-1, x),
                    new Term<GRBVar>(-1.5, y)));

            Assert.AreEqual(1.0,
                solver.GetVariable(solution, x), 1e-6);

            Assert.AreEqual(3.0,
                solver.GetVariable(solution, y), 1e-6);

            Assert.AreEqual(4.0,
                solver.GetVariable(solution, b), 1e-6);
        }
    }
}
