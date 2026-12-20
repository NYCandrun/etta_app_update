# Curriculum quality audit

Audited: `skill/etta-tutor/data/curriculum/` (12 subject files and `index.json`: 421 concepts, 38 projects), measured against the goals in `etta_app/README.md` (sections 1, 4 and 8) and the curriculum section of `etta_app_update/README.md`.
Method: four reviewers each read every concept and project in one stage of the curriculum (Foundations; Calculus and Linear Algebra; Physics; Astrophysics). The lead reviewer then checked the whole curriculum for missing topics, ran a read-only script over `index.json` to see which concepts each concept actually depends on (directly or through a chain), and re-read every high-severity concept and a sample of medium ones. That check dropped 3 findings, merged duplicates across reviewers, and changed 10 severities.
All four stages were audited, so no subject is missing from this report.
This is an audit only. As the owner asked, it does not propose a plan or schedule.

A few terms used below:
- **Prerequisite**: a concept that must be mastered before another one unlocks. "Upstream" means reachable through a chain of prerequisites.
- **Error pattern**: a named typical mistake the tutor uses to diagnose a wrong answer.
- **Tier**: the difficulty label (1 to 3) on each concept.

---

## Verdict

Concept by concept, the curriculum is good. Most of the 421 concepts have specific, testable objectives and real, topic-specific error patterns, and the 12 subjects cover the standard path from school algebra to an undergraduate astrophysics course. As a whole, though, it does not yet deliver what the app promises. Several bodies of knowledge that later topics need are taught nowhere: complex numbers, Fourier analysis and partial differential equations, waves and optics, probability and statistics, nuclear physics, and the basic tools of stellar astrophysics (virial theorem, Saha equation, cosmological distances). The prerequisite links also have many holes. A learner can unlock a concept before the material it uses, and astrophysics can open after only 25 concepts. Neither problem is cosmetic: in an app that unlocks topics strictly by prerequisites, a missing topic or link means a lesson the learner cannot actually follow.

## Scorecard

| Subject | Grade | Concepts | Reason |
|---|---|---|---|
| Algebra | B | 56 | Solid Algebra 1/2 with good error patterns. No complex numbers or Pythagorean theorem, and radicals come before the quadratics they need. |
| Trigonometry | B | 28 | Standard and well sequenced. Missing sum-to-product formulas, polar form of complex numbers, and spherical trigonometry, which later subjects use. |
| Precalculus | C | 25 | Functions and logarithms are sound. Many bridges are missing: parametric equations, circles, polar conics, sigma notation, counting, the number e. Its limits concepts are taught again in calculus. |
| Single-variable calculus | B | 51 | Full Calc I and II. The derivatives of exponentials and logarithms are wired as a dead end, so integration and series unlock without them. |
| Multivariable calculus | B | 33 | The standard sequence. Lacks div/grad/curl in spherical and cylindrical coordinates, the Laplacian, and a 3D dot product. |
| Differential equations | C | 27 | Good ODE core. No Fourier series, boundary-value problems or PDEs, and its systems module never requires linear algebra. |
| Linear algebra | B | 30 | Broad and modern. Uses only real numbers (no complex vectors, Hermitian or unitary matrices, or tensor products), which quantum mechanics needs. The Fourier concept has no calculus upstream. |
| Classical mechanics | B | 39 | Wide scope through Lagrangian mechanics and special relativity. Prerequisite links are broken in places. Missing waves, central-force motion, calculus of variations and the virial theorem. |
| Electromagnetism | C | 30 | Good misconception lists. Circuits cannot reach capacitors, and fields in matter, the dipole, the vector potential and all interference and diffraction are missing. |
| Thermodynamics & stat mech | C | 23 | Classical half is solid. The quantum-statistics half sits before quantum mechanics with the dependency reversed, and chemical potential is missing. |
| Quantum mechanics | B | 32 | Griffiths-level scope. It rests on mathematics nothing teaches (complex numbers, Fourier transform, Hermitian operators, tensor products), and lacks the finite well, the measurement postulate, and the 21-cm hyperfine line. |
| Astrophysics | C | 47 | Each concept is good on its own. The route is weak: the physics it needs (virial theorem, Saha, nuclear physics, distances, statistics) is untaught, and several links point forward. |

## Missing for the goals of the app

"Newer app" means the topic list in `src-tauri/src/curriculum/data/` (titles only).

### Needed by later topics (a concept already in the curriculum uses it)

| Topic | Why | Where it would go | Newer app |
|---|---|---|---|
| Complex numbers, polar form, Euler's formula e^(iθ) | Used by precalc_007, diffeq_011, diffeq_023, linalg_017, em_018 (phasors), em_025 and all of quantum mechanics, but taught nowhere (no objective mentions complex arithmetic). | Algebra after alg_049. Polar form in trigonometry, and Euler's formula after calc1_049. | Yes ("Complex Numbers Introduction") |
| Fourier series, Fourier transform, boundary-value problems, PDEs by separation of variables (heat, wave, Laplace) | em_008, em_022, qm_005, qm_009, qm_015 and astro_041/042 use them. Only linalg_027 previews Fourier series, and it has no calculus upstream. | New differential-equations module at the end. | Partly (Fourier series, PDE intro, BVP. No Fourier transform) |
| Waves and physical optics: wave equation, superposition, standing waves, interference, diffraction, Rayleigh criterion | em_022, qm_002 (double slit, electron diffraction), astro_004 (resolving power) and astro_008 (Doppler) need them. No concept mentions interference. | Mechanics after oscillations, plus an optics module in electromagnetism after em_026. | No |
| Probability and statistics for data: distributions, mean and variance, error propagation, fitting with chi-squared | Born-rule probabilities (qm_004, qm_012), stat mech (thermo_014–017) and the lab-style and astrophysics projects (astro_proj_03 requires chi-squared fitting) all rely on them. | A short bridge before physics, plus an observational-statistics concept early in astrophysics. | Partly (bridge concepts only; full subject deferred) |
| Pythagorean theorem and basic geometry (similar triangles, circles) | alg_019 (distance formula), trig_006–009 and the conics assume them. | Algebra module 5, or the first trigonometry concept. | Yes |
| Parametric equations and their calculus | calc1_041, mvc_005, mech_002/004 and calc1_proj_01 (cycloid) assume them. | Precalculus after trig_025, and calculus before calc1_041. | Yes |
| Sigma notation, counting (permutations and combinations), the number e and ln as explicit objects | calc1_025, thermo_016 (counting microstates), calc1_014/015. | Precalculus (objectives in precalc_015, precalc_017, precalc_010/011). | Partly (sigma and combinatorics yes; e no) |
| Conics in polar form and the focus-directrix definition | mech_025 (Kepler's laws) and precalc_proj_02 need r = ed/(1+e cos θ). | Precalculus after precalc_021. | No |
| Spherical trigonometry | astro_001 asks for coordinate conversion "using spherical trigonometry". | Trigonometry capstone, or a bridge at the start of astrophysics. | No |
| Vector calculus in spherical and cylindrical coordinates, the Laplacian, vector identities | em_008, qm_015 and astro_012 use them. | Multivariable calculus after mvc_024. | No |
| Complex vector spaces: Hermitian and unitary matrices, tensor (Kronecker) products | qm_011–014 and qm_030–032 (entanglement, density matrices, qubits) are built on them. | Linear algebra after linalg_022. | Partly (tensor products in QM only) |
| Index notation and tensors, metric, geodesic equation | mech_028, mech_039, astro_032 and astro_035 use them. | Linear algebra, or between astro_031 and astro_032. | Yes ("General Relativity Primer") |
| Calculus of variations and Hamilton's principle | mech_031 asks the learner to derive Euler-Lagrange from it. Also calc1_proj_01 and astro_031. | Mechanics before mech_031. | No |
| Central-force motion: effective potential, orbit equation, reduced mass | mech_025 derives Kepler's laws, and astro_009 and astro_044 need M1+M2. | Mechanics between mech_024 and mech_025. | Yes |
| Relativistic velocity addition and Doppler shift | astro_008, and mech_038's own error pattern. | Mechanics after mech_037. | No |
| Electric dipole and multipole expansion; magnetic vector potential and gauge | em_027, em_029, qm_029 (dipole); em_028 (retarded potentials). | Electromagnetism modules 1–2 and 4. | No |
| Thomson scattering, synchrotron radiation, bremsstrahlung | astro_021, astro_023 (Eddington limit), astro_029. | Electromagnetism after em_029. | No |
| Nuclear physics basics: binding energy, mass defect, beta decay, Coulomb barrier and Gamow peak | astro_014, astro_019, astro_039 assume them. Nothing in the curriculum covers nuclei. | End of quantum mechanics, or before astro_014. | Only stellar fusion and nucleosynthesis inside astrophysics |
| Chemical potential and the grand canonical ensemble; Saha and Boltzmann equations | thermo_019, thermo_021, thermo_023 (μ → 0), astro_007 (spectral sequence), astro_025, astro_038. | Thermodynamics after thermo_017; Saha between astro_006 and astro_007. | No |
| Virial theorem | astro_012 (central temperature), astro_016 (Jeans criterion), cluster masses. | Mechanics (gravitation) or start of stellar structure. | No |
| 3D box, density of states, relativistic degenerate gas | thermo_021, astro_020 (Chandrasekhar limit "from relativistic degeneracy"). | Quantum mechanics before qm_015; thermo_021. | No |
| Hyperfine structure and the 21-cm line | astro_024, astro_026. | Quantum mechanics after qm_026. | No |
| Cosmological distances (comoving, luminosity, angular-diameter) | astro_042, astro_043, astro_proj_03, astro_proj_04. | Astrophysics after astro_035. | No |
| Polytropes and Lane-Emden; star clusters and isochrones | Required by astro_proj_02 and astro_proj_01, respectively. | Astrophysics stellar modules. | No |

### Standard in a course like this

| Topic | Why | Where it would go | Newer app |
|---|---|---|---|
| Units, dimensional analysis, order-of-magnitude estimation | The core habit of physics and astrophysics. No concept teaches it (only scientific notation in alg_004). | Algebra (formulas) and a bridge at the start of mechanics. | No |
| Numerical methods: Newton's method, Runge-Kutta, a programming/tools primer | At least 9 projects ask for simulations (three-body, Ising, Schrödinger, Lane-Emden, Lotka-Volterra). Only Euler's method and numerical integration are taught. | Calculus after calc1_017; differential equations after diffeq_010. | Euler and numerical integration only |
| Fluid basics: pressure, buoyancy, continuity, Euler equation, sound speed, shocks | astro_012, astro_016 (sound speed in the Jeans criterion), accretion, supernova blast waves. | Mechanics, or before astro_016. | No |
| Fields in matter (polarization P and D; magnetization M and H) | A core E&M chapter, and needed for em_021's boundary conditions and em_026's refractive index. | Electromagnetism after em_007 and em_014. | Yes |
| Geometric optics and telescopes | astro_004 describes telescopes with no optics behind it. | Electromagnetism after em_026. | No |
| Radiative transfer (optical depth, source function, stellar atmospheres) | The core of observational astrophysics. Used by astro_013 and astro_024. | Astrophysics after astro_005. | No |
| Mechanics basics: power, static equilibrium, rotational kinetic energy, pendulums | Taught in every introductory mechanics course; absent here. | Mechanics modules 3, 5 and 6. | Partly (power, systems of particles) |
| Quantum mechanics basics: finite well, momentum operator in position space, measurement postulate, variational method, ladder operators, WKB | Standard Griffiths chapters. Several are used by the projects. | Quantum mechanics modules 2–4 and 8. | Partly (finite well, measurement, variational) |
| Calculus extras: hyperbolic functions, binomial series, average value, polar calculus | Used by mechanics (terminal velocity), relativity and astrophysics approximations. | Calculus modules 4, 8, 12 and 14. | Partly |
| Thermodynamics: reversible vs irreversible processes, Stirling's approximation, heat transfer | Entropy and the move from counting microstates to temperature rest on them. | Thermodynamics modules 1, 3 and 6. | No |
| Linear algebra: Invertible Matrix Theorem, column picture Ax = b | The organising results of a first course. | Linear algebra modules 1 and 3. | Yes |
| Differential equations: phase line and stability, reduction of order | Bridges to diffeq_024, and justifies the repeated-root solution. | Differential equations modules 1 and 4. | Yes |
| Astrophysics: Cepheids, galaxy clusters, s- and r-process nucleosynthesis | astro_003 relies on Cepheids; clusters are the classic dark-matter evidence; astro_045 assumes heavy-element origins. | Astrophysics modules 5 and 9. | Partly (clusters, nucleosynthesis) |
| Precalculus: circles, logistic functions, fraction and percent review | Basic objects that later concepts and precalc_proj_01 use. | Precalculus and algebra module 1. | Partly |

### Nice to have

| Topic | Why | Where it would go | Newer app |
|---|---|---|---|
| Complex analysis (contour integrals, residues) | Common in a physics math-methods course, but nothing downstream requires it. | Optional, after complex numbers. | No |
| Particle physics primer (Standard Model, cross-sections) | Makes astro_039 (big bang nucleosynthesis) and astro_046 (dark-matter candidates) more than descriptive. | End of quantum mechanics. | No |
| Chaos and nonlinear dynamics | mech_proj_01 asks the learner to identify chaos. | Mechanics after mech_034. | Yes |
| Tides and the Roche limit | astro_011's error pattern refers to it. | Mechanics (gravitation). | No |
| Relativistic electrodynamics; waves in conductors | Final chapters of a full E&M course. | Electromagnetism. | Waveguides only |
| Matrix exponential; multivariable Taylor expansion; mathematical induction; logarithmic scales; small-angle approximations | Useful links between subjects. | Various. | Some (induction) |

## The most important concept-level problems

1. **Complex numbers are never taught** (precalc_007 *Zeros of Polynomial Functions*, diffeq_011 *Homogeneous Equations with Constant Coefficients*, linalg_017 *Complex Eigenvalues*, em_018 *AC Sources, Phasors, and Impedance*, all of quantum mechanics). These concepts ask for complex roots, complex exponentials and complex impedance. Fix: add a complex-numbers concept in algebra and Euler's formula after calc1_049, and make these concepts depend on them.
2. **calc1_024 *Antiderivatives*.** Its objectives include exponential antiderivatives and ∫1/x = ln|x|, but calc1_014/015 (derivatives of exp and log) and calc1_013 (inverse trig) are not upstream. Because every integration, series and differential-equations concept descends from calc1_024, the whole second half of calculus unlocks without d/dx eˣ. Fix: add calc1_015 and calc1_013 as prerequisites.
3. **thermo_019 *Identical Particles and Quantum Statistics*, thermo_020 *Blackbody Radiation*, qm_001 *The Failures of Classical Physics*, qm_021 *Symmetry of Multi-Particle Wave Functions*.** The dependency runs the wrong way. Thermodynamics teaches bosons, fermions and spin before quantum mechanics, and qm_001 and qm_021 require those thermodynamics concepts, so the first quantum lesson depends on Bose-Einstein statistics. thermo_021 (Fermi gas) also needs quantized box levels that are not upstream. Fix: have qm_001 introduce Planck (prerequisites em_024, thermo_017, mech_038), make thermo_019/020/021 depend on qm_021 and qm_007, and remove thermo_019 from qm_021.
4. **diffeq_022/023 *Systems and Phase Portraits*, *Solving Linear Systems with Eigenvalues*.** These solve x' = Ax with eigenvalues, eigenvectors and generalized eigenvectors, but no linear-algebra concept is upstream. diffeq_024 uses the Jacobian with no partial derivatives upstream. Fix: add linalg_015 and linalg_017 to diffeq_023, and mvc_010 to diffeq_024.
5. **linalg_027 *Inner Product Spaces and Fourier Series Preview*.** Every objective is an integral, but no calculus concept is upstream; linear algebra as a whole reaches no calculus at all. Fix: add calc1_031 and calc1_032.
6. **em_008 *Laplace's and Poisson's Equations*.** Asks the learner to solve Laplace's equation in spherical coordinates, with no PDE method, Legendre polynomials (diffeq_027) or Fourier series upstream. Fix: a separation-of-variables concept in differential equations, plus diffeq_027 as a prerequisite.
7. **qm_009 *Free Particle and Wave Packets*.** Builds wave packets "using Fourier transforms", which nothing teaches; its math prerequisite is power series (calc1_048). Fix: Fourier transform concept upstream.
8. **mech_017 *Torque and Rotational Dynamics*.** Atwood machines with massive pulleys and rolling need F = ma with tension, but Newton's laws (mech_005, mech_006) are not upstream. Fix: add mech_006.
9. **mech_001 *Position, Velocity, and Acceleration*.** Objective 2 derives the constant-acceleration equations by integration, but no integration concept is upstream (only calc1_005 and calc1_008). Fix: add calc1_028, or verify the equations by differentiation instead.
10. **em_010 *DC Circuit Analysis* and em_018 *AC Sources, Phasors, and Impedance*.** Both use capacitors, but em_007 *Capacitance* is not upstream (em_007 feeds nothing at all). em_010 also solves RC transients without first-order ODEs (diffeq_005) upstream. Fix: add em_007 and diffeq_005, plus complex numbers for em_018.
11. **mech_025 *Kepler's Laws and Orbital Mechanics*.** One 20-minute lesson is asked to derive all three Kepler laws, relate orbit shape to energy and angular momentum, and do Hohmann transfers. The effective potential, orbit equation and reduced mass are taught nowhere, and ellipses (precalc_019/021) are not upstream. Fix: split it into central forces and two-body reduction, Kepler's laws, and orbital maneuvers, and add the conic prerequisites.
12. **astro_012 *Hydrostatic Equilibrium* and astro_016 *Star Formation*.** They use g = GM(r)/r², the ideal gas law and the virial theorem, but Newtonian gravitation (mech_023/024), thermo_002 and any virial-theorem concept are absent. astro_012 unlocks after only 68 concepts. Fix: add mech_024 and thermo_002 (and mech_018, em_013 for star formation), and a virial-theorem concept.
13. **astro_014 *Nuclear Energy Generation*.** Asks for energy release from binding energies and mass defect, with no nuclear physics anywhere. qm_010 (tunneling) is listed, but no objective uses the Coulomb barrier. Fix: nuclear-physics concept upstream and a Gamow-peak objective.
14. **astro_032 *Einstein's Field Equations and the Schwarzschild Solution*.** Asks the learner to *derive* perihelion precession, light deflection and redshift in one lesson, with no tensor or geodesic groundwork. astro_035 likewise derives the Friedmann equations "from Einstein's field equations". Fix: split the concept, change "derive" to "compute/apply", and use the Newtonian Friedmann derivation.
15. **astro_001 *The Celestial Sphere and Coordinate Systems*.** Requires spherical trigonometry, which nothing teaches, and has only 25 concepts upstream, so astrophysics opens during the foundations stage. The product spec says it requires all of the physics stage. Fix: teach or remove the spherical-trigonometry objective, and decide deliberately how astrophysics should be gated.
16. **alg_046 *Solving Radical Equations*.** Squaring √(x+3) = x−3 gives a quadratic, but quadratic solving (alg_047) and binomial squares (alg_033) come later and are not upstream. Fix: add alg_047 and alg_033, or move the radicals module after quadratics.
17. **trig_021 *Solving Advanced Trigonometric Equations*.** Objective 2 and an error pattern use sum-to-product formulas, which no concept teaches. trig_018 also omits the power-reduction formulas that calc1_032 *Trigonometric Integrals* needs. Fix: add a product-to-sum concept, and a power-reduction objective.
18. **Error patterns that name a correct fact as the mistake.** In these concepts the tutor would steer the learner away from a true statement: precalc_024 (limit 0 when the denominator degree is higher, which is true), calc1_031 (v needs no constant), calc1_051 (differentiation keeps the radius of convergence), mvc_027 (Green's theorem does not need a simply connected region), linalg_010 (rank-nullity uses columns), linalg_018 (the steady state *is* the eigenvector for the largest eigenvalue, 1), thermo_023 (condensation does not require weak interactions). Fix: reword each to name the wrong belief.
19. **calc1_001 *Formal Definition of a Limit*.** Epsilon-delta proofs gate every derivative and integral. An adult who stalls on proofs cannot reach calculus. Fix: hang calc1_002 on precalc_023 and make calc1_001 enrichment.
20. **astro_022 *Black Holes* and astro_030 *Galaxy Evolution and Mergers*.** They point forward. astro_022 teaches the Schwarzschild metric before the general-relativity module, which then teaches it again. astro_030 teaches ΛCDM and cosmic time with no cosmology upstream, and astro_042 (large-scale structure) depends on it, reversing the natural order. Fix: re-point these prerequisites (astro_032 before astro_022; astro_037 before astro_030; drop astro_030 from astro_042).

## Prerequisite and ordering problems

**How serious they are.** The engine unlocks a concept as soon as its own listed prerequisites are held (`references/engine.md`), and offers concepts "leading to the learner's target subject first". There is no gate on whole subjects. Every missing link is therefore a live risk: a learner aiming at astrophysics will be offered concepts whose real foundations are missing. The newer app avoids this by anchoring each subject on the previous subject's capstone. The audited graph keeps fine-grained links instead, so they have to be correct.

**Missing mathematics, confirmed by script** (each concept below does *not* have the listed concepts upstream):

| Concept | Needs but cannot reach |
|---|---|
| mech_001 | calc1_024 / calc1_028 (integration), trig_026 (vectors) |
| mech_005 | trig_026, trig_006 (vectors, right triangles for inclines) |
| mech_016 | mech_014 (centre of mass), mvc_022 (spherical integrals) |
| mech_025 | precalc_019, precalc_021 (ellipses, conics) |
| em_008 | diffeq_027, linalg_027, mvc_022 |
| em_010, em_018 | em_007 (capacitors); em_010 also diffeq_005 |
| em_025 | linalg_003 (matrix multiplication for Jones matrices) |
| thermo_004 | mech_009 (work) |
| thermo_014 | mech_012 (momentum, for pressure from collisions) |
| qm_009, qm_011 | linalg_027 (function inner products); no Fourier transform or complex inner product exists |
| qm_015 | diffeq_027 (Legendre polynomials) |
| qm_020 | em_014 (magnetic dipole energy) |
| diffeq_008 | calc1_034 (partial fractions for logistic), diffeq_005, calc1_015 |
| diffeq_023 / diffeq_024 | linalg_015, linalg_017 / mvc_010 |
| linalg_027 | any integration concept |
| calc1_024, calc1_030, calc1_049 | calc1_014 / calc1_015 (exp and log derivatives) |
| astro_012 | mech_023, mech_024, thermo_002, calc1_028 |
| astro_013 | thermo_005, thermo_020 / astro_005 |
| astro_016 | mech_024, mech_018, em_013 |
| astro_018 | thermo_021 (degenerate matter, for the helium flash) |
| astro_026 | astro_008, astro_024 (Doppler, 21-cm) |
| trig_020, precalc_010, alg_019 | alg_049; alg_043 (roots, rational exponents) |

**Graph-level oddities.**
- *Subjects open too early.* Astrophysics opens after 25 concepts (astro_001), against the spec's "all of Phase 3". Trigonometry opens after 2 algebra concepts (trig_001 needs only alg_001 and alg_019). Linear algebra reaches no calculus at all, though the spec places it after single-variable calculus. Thermodynamics (thermo_001 needs only mvc_010) reaches no mechanics, though the spec makes mechanics its prerequisite.
- *Opens late.* Quantum mechanics needs 132 concepts before qm_001, partly because of the thermodynamics link in problem 3 above.
- *Dead ends that should gate something.* em_007 Capacitance (should gate em_010, em_018), em_014 Magnetic dipoles (qm_020, astro_021), linalg_017 Complex eigenvalues (diffeq_023, quantum mechanics), linalg_021 Least squares (data-fitting projects), calc1_013 Inverse-function derivatives and calc1_015 (integration), calc1_017 Linear approximation (physics approximations), qm_020 Measurement (qm_030 entanglement), mech_014 Centre of mass (mech_016), diffeq_021 Dirac delta (point charges, delta potentials), thermo_006 Heat capacity (thermo_005 uses Cv).
- *Reversed order.* thermo_019 before qm_021 (problem 3). Hubble's law (astro_036) after the Friedmann equations (astro_035). astro_030 before cosmology and astro_042. thermo_005 uses Cv and γ before thermo_006 defines them. Algebra's Functions module comes after the quadratic-function graphing that uses function notation (alg_050 cannot reach alg_052).
- *Over-gating.* mech_030 requires mvc_015 Lagrange multipliers (tier 3), which no objective uses, but cannot reach potential energy (mech_010), which it does use. astro_043 (lensing) requires all of large-scale structure. calc1_001 (epsilon-delta) gates all of calculus.
- *Very long chains.* The deepest concept (astro_029) sits at the end of a 71-concept chain. That is natural for a curriculum of this length and not a defect in itself, but it makes every missing link in that chain more costly.

## Projects

- **Projects need material nothing teaches.** Logistic growth (precalc_proj_01), parametric curves (calc1_proj_01), Euler angles (mech_proj_02), chaos and Runge-Kutta (mech_proj_01), the Ising model and Metropolis rule (thermo_proj_02), transfer functions and Bode plots (em_proj_01), the finite and double well (qm_proj_01), tensor products and measurement (qm_proj_03), isochrones (astro_proj_01), Lane-Emden polytropes (astro_proj_02), chi-squared fitting and luminosity distance (astro_proj_03), the sound horizon and angular-diameter distance (astro_proj_04).
- **Required-concept lists are often wrong.** em_proj_02 requires Biot-Savart instead of retarded potentials. astro_proj_02 requires separable ODEs instead of numerical methods. mech_proj_02 requires Noether's theorem instead of the inertia tensor. alg_proj_01 lists rationalizing but not square roots. precalc_proj_03 lists the binomial theorem, which it does not use.
- **Scientific problems.** diffeq_proj_01 asks the learner to classify the Lotka-Volterra centre by linearization, which is the inconclusive case, and Euler's method visibly drifts on its closed orbits. diffeq_proj_02 asks for critical damping in a car suspension, which real suspensions deliberately avoid. trig_proj_02 predicts sunrise times from a day-length fit. mvc_proj_01 is not a well-posed Lagrange-multiplier problem. thermo_proj_03 only repeats thermo_020's own objective. alg_proj_04 asks the learner to derive a height function from physics not yet taught.
- **Coverage.** Astrophysics has 4 projects for 14 modules, with none on compact objects, galaxies and dark matter, or exoplanets. Neither example in the product spec (mass of Jupiter from its moons; distance to Andromeda by two methods) appears. Many projects in physics and astrophysics require programming, which no concept prepares.
- **Good projects.** trig_proj_03 (geometric proof of the addition formulas), em_proj_03 (displacement current), linalg_proj_01–03, calc1_proj_03 and qm_proj_02 are well chosen and well scoped.

## What is good and should not be touched

- The concept granularity (one idea per roughly 20-minute lesson) and the three-objective format work well across the curriculum.
- Most error patterns are real, specific misconceptions a teacher would recognise, for example alg_033 squares_binomial_as_a_squared_plus_b_squared, trig_020 divides_both_sides_by_trig_function_losing_solutions, calc1_035 assumes_integral_converges_because_integrand_approaches_zero, em_003 uses_total_charge_instead_of_enclosed_charge_in_gauss_law, qm_008 uses_n_instead_of_n_plus_half_in_energy_levels, astro_044 forgets_radial_velocity_gives_minimum_mass_not_true_mass.
- The subject sequences are well built: factoring (alg_034–038), the polynomial-zeros chain, the logarithm concepts, FTC split into three, the complete Calc II applications, the Laplace-transform sequence, series and Frobenius feeding quantum mechanics, the multivariable sequence from vectors to Stokes, perturbation theory through selection rules, and the laws of thermodynamics.
- Several good cross-subject links already exist: mech_022 and mech_028 rest on linalg_015; qm_028/029 feed astro_006 and astro_025; em_024 feeds radiation pressure in astrophysics; thermo_021 feeds white dwarfs.
- Mechanics, linear algebra and quantum mechanics reach further than most self-study paths: non-inertial frames, the inertia tensor, Hamiltonian mechanics, four-vectors, the SVD, entanglement.
- Physics statements in the objectives are almost all correct.

---

## Appendix: surviving findings by subject

Severity: **H** high, **M** medium, **L** low. Findings marked † were re-graded by the lead reviewer. Missing topics are listed in the section above and are not repeated here.

**Verification notes.** Dropped as wrong or overstated: linalg_019's "orthogonality implies independence" pattern (an orthogonal set that contains the zero vector is dependent, so the pattern is defensible); the precalc_005 tier complaint (too minor to matter); astro_028's E-number/inclination pattern (a real confusion). Downgraded: alg_019 H→M, trig_021 H→M, precalc_024 H→M, astro_022 H→M, astro_030 H→M, trig_011 M→L (the pattern is vacuous, not harmful), diffeq_012 M→L (the pattern is right for general functions), thermo_018 M→L, mech_020 M→L (it does add the quality factor Q), astro_022's derivation wording kept at L. Every "high" in the auditors' reports was re-read and confirmed against the concept text, and its upstream claims were re-checked by script.

### Algebra
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| alg_046 | prerequisites | H | Radical equations square to quadratics; alg_047 and alg_033 are not upstream. | Add alg_047, alg_033, or move module 10 after module 11. |
| alg_019 | prerequisites | M† | The distance formula needs square roots and the Pythagorean theorem; only alg_001 is upstream. | Move the distance and midpoint formulas to a later concept. |
| alg_004 | duplicate | M | The exponent rules repeat alg_029. | Limit alg_004 to the meaning of exponents and scientific notation. |
| alg_009 | prerequisites | M | Rearranging formulas comes before solving equations; square-root domains come before roots. | Evaluate formulas only. |
| alg_045 | prerequisites | M | Conjugates need (a+b)(a−b); alg_033 is not upstream. | Add alg_033. |
| alg_040 | prerequisites | M | Complex fractions need addition of rational expressions (alg_041). | Move the objective. |
| alg_050 | ordering | M | Function language is used before the Functions module. | Move alg_052/053 earlier and add the link. |
| alg_049 | correctness | M | "Type of solutions" implies complex roots, which are never taught. | Add complex numbers, or say "real solutions". |
| alg_020 | error_patterns | L | The negative-slope pattern reads as if the correct idea were the error. | Reword. |
| alg_032 | error_patterns | L | The pattern is garbled (coefficients have no exponents). | Use 3x·4x = 7x². |
| alg_044, alg_039, alg_056 | error_patterns | L | Each has two patterns that describe the same mistake. | Replace one in each. |
| alg_055 | objectives | L | The graphical inverse (reflection in y = x) is missing, though precalc_011 needs it. | Add the objective. |
| alg_proj_04 / 03 / 01 | project | M/L | Physics derivation not yet taught; modular arithmetic implied; wrong required concepts. | See the Projects section. |

### Trigonometry
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| trig_021 | prerequisites | M† | Sum-to-product formulas are never taught; one pattern is generic filler. | Add the concept, or drop objective 2. |
| trig_018 | scope_too_big | M | Two lessons in one; no power-reduction formulas, which calc1_032 needs. | Split it and add power reduction. |
| trig_025 | scope_too_big / prerequisites | M | Conversion plus polar graphs; trig_019 (arctan) not upstream. | Split; add trig_019. |
| trig_026 | prerequisites | M | Direction angles need trig_019; requiring polar graphs delays vectors. | Prerequisites trig_006 and trig_019. |
| trig_020 | prerequisites | M | Factoring and the quadratic formula are not upstream. | Add alg_049. |
| trig_012 | scope_too_big | M | Basic graphs plus the full A sin(Bx−C)+D form. | Split. |
| trig_001 | prerequisites | M | The entry point needs only 2 algebra concepts. | Add the cross-subject links. |
| trig_011 | correctness | L† | tan and sec have identical domains, so the pattern describes no possible error. | Use tan versus cot. |
| trig_010 | duplicate | L | Reference angles repeat trig_003. | Refocus on evaluating with signs. |
| trig_006 | prerequisites | L | Pythagorean theorem and inverse-sine key are untaught. | Add both. |
| trig_027 | error_patterns | L | Refers to the cross product, taught only in mvc_003. | Replace. |
| trig_proj_02 / 03 | project | L | Day length versus sunrise time; missing trig_011. | Reword; add. |

### Precalculus
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| precalc_007 | prerequisites | H | Complex zeros and conjugate pairs without complex numbers. | Complex-numbers prerequisite, or real zeros only. |
| precalc_024 | correctness | M† | The error pattern states a true fact. | Replace it. |
| precalc_023–025 | duplicate | M | Nearly identical to calc1_002–004, including identical patterns. | Keep the precalculus versions informal. |
| precalc_004 | duplicate | M | Repeats alg_056 and alg_054. | Refocus on composition order, or delete. |
| precalc_010 | objectives / prerequisites | M | e is never introduced; rational exponents not upstream. | Add an e objective; add alg_043. |
| precalc_015 | objectives | M | No sigma notation, though calc1_025 assumes it. | Add it. |
| precalc_017 | objectives | M | C(n,k) is never taught as a count, though thermo_016 needs that. | Add a counting objective; drop the precalc_016 prerequisite. |
| precalc_008 | prerequisites | M | Oblique asymptotes need precalc_006. | Add it. |
| precalc_003 | prerequisites | M | Difference quotients need alg_033 and alg_041; one pattern refers to calculus. | Add them; replace the pattern. |
| precalc_023 | prerequisites | M | Rationalizing (alg_045) not upstream. | Add it. |
| precalc_014 | objectives | M | No logistic growth, though precalc_proj_01 uses it. | Add it. |
| precalc_021 | objectives | M | No focus-directrix or polar form. | New concept. |
| precalc_001 | prerequisites | L | Uses continuity before it is defined. | Rephrase. |
| precalc_proj_01 / 02 / 03 | project | M/L | See the Projects section. | — |

### Single-variable calculus
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| calc1_024 (and calc1_014 dead end) | prerequisites | H | Exp and log derivatives are not upstream of any integration, series or ODE concept. | Add calc1_015 and calc1_013. |
| calc1_034 | prerequisites | M | Polynomial division, ln and arctan not upstream. | Add precalc_006. |
| calc1_012 | prerequisites | M | Uses exponentials before calc1_014. | Restrict the objective. |
| calc1_013 | prerequisites | M | trig_019 not upstream; arcsec pattern does not match the objectives. | Add it; fix the pattern. |
| calc1_045 | prerequisites | M | Uses L'Hôpital (calc1_018), which is not upstream. | Add it. |
| calc1_001 | ordering | M | Epsilon-delta gates all of calculus. | Make it enrichment. |
| calc1_003 | duplicate | M | Duplicates precalc_025. | Refocus. |
| calc1_031 | correctness | M | The pattern treats a correct step as an error. | Replace it. |
| calc1_051 | correctness / objectives | M | False pattern on radius of convergence; reaches forward into DEs; "Bessel preview" is not quizzable. | Replace. |
| calc1_046 | scope_too_big | M | Five convergence tests in one lesson. | Split. |
| calc1_041 | prerequisites | M | Parametric arc length without parametric curves. | Add a parametric concept. |
| calc1_024, calc1_010, calc1_026, calc1_002 | error_patterns | L | Correct answer named as the error, vague patterns, near-duplicates. | Replace. |
| calc1_021 | scope_too_big | L | Concavity has no objective of its own. | Split. |
| calc1_proj_01 / 03 | project | M/L | Improper integrals and parametric curves needed; Nilakantha is not from arctan. | Fix required concepts. |

### Multivariable calculus
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| mvc_024 | prerequisites / scope | M | Curl needs the cross product (mvc_003), which is not upstream; tier 1 is too low for div/curl. | Add mvc_003; split it. |
| mvc_027 | correctness | M | False "simply connected" requirement. | Replace with an inner-boundary pattern. |
| mvc_010 | prerequisites | M | Chain rule and exp/log derivatives not upstream. | Add calc1_011 and calc1_015. |
| mvc_019 | scope_too_big | M | Three lessons in one. | Split. |
| mvc_016 / 018 | prerequisites | L | u-substitution and trig integrals not upstream. | Add calc1_030 and calc1_032. |
| mvc_013, mvc_015, mvc_006 | error_patterns | L | Non-misconception, filler, and an untaught product rule. | Replace. |
| mvc_007 | scope_too_big | L | Arc length, curvature and the TNB frame in one lesson. | Split out motion in space. |
| mvc_022 | correctness | L | Math versus physics spherical conventions are never reconciled. | Add an objective. |
| mvc_023 | prerequisites | L | Uses 3×3 determinants. | Add linalg_005. |
| mvc_proj_01 / 02 | project | M | Ill-posed; assumes E&M not yet taught. | Reformulate. |

### Differential equations
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| diffeq_022 / 023 / 024 | prerequisites | H | No linear algebra or partial derivatives upstream. | Add linalg_015, linalg_017 and mvc_010. |
| diffeq_011 | prerequisites | H | Complex roots without complex numbers. | Complex-numbers prerequisite. |
| diffeq_003 | prerequisites | M | ∂f/∂y without partial derivatives. | Add mvc_010, or explain ∂f/∂y in the objective. |
| diffeq_008 | prerequisites | M | Logistic and mixing problems without partial fractions or linear ODEs. | Add calc1_034 and diffeq_005. |
| diffeq_027 | scope_too_big | M | Two special-function families in one lesson; the source of Bessel's equation is untaught. | Split. |
| diffeq_012 | correctness | L† | The pattern is right only for general functions. | Reword. |
| diffeq_017 | prerequisites | L | The mechanical-electrical analogy needs diffeq_015. | Add it. |
| diffeq_007, diffeq_020 | error_patterns | L | Title cannot be searched; near-duplicate patterns. | Retitle; replace. |
| diffeq_021 | objectives | L | The sifting property is not an objective. | Make it objective 1. |
| diffeq_proj_01 / 02 / 03 | project | M/L | See the Projects section. | — |

### Linear algebra
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| linalg_027 | prerequisites | H | Integrals with no calculus upstream. | Add calc1_031 and calc1_032. |
| linalg_020 | ordering | M | QR least squares comes before least squares. | Move it to linalg_021. |
| linalg_029 | prerequisites | M | Spectral radius without eigenvalues. | Add linalg_015. |
| linalg_017 | prerequisites | M | No complex numbers; duplicates ODE material. | Add the prerequisite; refocus. |
| linalg_022 | prerequisites | M | Proving real eigenvalues needs complex vectors. | Add linalg_017; tier 3. |
| linalg_018 | correctness | M | The pattern states a true fact; Cayley-Hamilton is unrelated. | Replace; retitle. |
| linalg_010 | correctness | L | Rows and columns are inverted in the pattern. | Rename. |
| linalg_025 | prerequisites | L | Pseudoinverse without least squares. | Add linalg_021. |
| linalg_026 | duplicate | L | Repeats linalg_008. | Re-scope. |
| linalg_028, linalg_001 | error_patterns | L | LDL is never taught; one pattern is a notational slip. | Replace. |
| linalg_proj_03 | project | L | Conditioning is not explored. | Add a QR comparison. |

### Classical mechanics
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| mech_017 | prerequisites / scope | H | F = ma not upstream; three lessons in one; no rotational kinetic energy or statics anywhere. | Add mech_006; split. |
| mech_001 | prerequisites | H | Integration not upstream. | Add calc1_028. |
| mech_025 | scope_too_big | H | Three lessons; central-force theory untaught; conics not upstream. | Split; add prerequisites. |
| mech_016 | prerequisites | M | Centre of mass and spherical integrals not upstream. | Add mech_014 and mvc_022. |
| mech_024 | prerequisites | M | Angular momentum not upstream. | Add mech_018. |
| mech_030 | prerequisites | M | Potential energy not upstream; unused Lagrange multipliers required. | Swap mvc_015 for mech_011. |
| mech_005 | prerequisites | M | 2D vectors not upstream. | Add trig_026. |
| mech_014 | scope_too_big | M | Centre of mass and rocket equation are unrelated lessons. | Split. |
| mech_012 | correctness | M | The F = dp/dt variable-mass pattern is itself a trap. | Move it to the rocket concept and reword. |
| mech_029 | scope_too_big | M | The asymmetric top needs elliptic functions; Euler angles are absent. | Limit scope; add Euler angles. |
| mech_031 | objectives | M | Calculus of variations is untaught. | New concept. |
| mech_037 | objectives | M | No velocity addition or relativistic Doppler. | New concept. |
| mech_020 / 021 | duplicate | L† | Partly re-solve diffeq_015/016. | Refocus on Q and resonance width. |
| mech_019 | objectives | L | No pendulums. | Add them. |
| mech_015 | tier / ordering | L | Tier 1 gated behind tier 2; overlaps mech_004. | Re-link. |
| mech_003, mech_007 | ordering | L | Point forward to non-inertial frames. | Move objectives. |
| mech_009 | error_patterns / prerequisites | L | "Total versus net force" is incoherent; line integrals not upstream. | Replace; restrict to 1D. |
| mech_027 | error_patterns | L | Duplicate Coriolis patterns. | Replace one. |
| mech_proj_01 / 02 | project | M | See the Projects section. | — |

### Electromagnetism
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| em_010 | prerequisites | H | Capacitors and first-order ODEs not upstream. | Add em_007 and diffeq_005. |
| em_018 | prerequisites | H | Capacitors and complex numbers not upstream. | Add both. |
| em_008 | prerequisites | H | No PDE methods, Legendre polynomials or Fourier series upstream. | Add them. |
| em_022 | prerequisites / error_patterns | M | No wave-equation background; filler patterns; polarization duplicated. | Waves concept; replace patterns. |
| em_007 | objectives | M | Dielectrics reduced to κ; P and D absent; pattern belongs to em_010. | New concept; move pattern. |
| em_014 | title | M | Promises magnetization but does not teach it; duplicate patterns. | Add M and H, or retitle. |
| em_019 | scope_too_big | M | Power, resonance and filters in one lesson. | Split. |
| em_021 | objectives | M | Boundary conditions between media need D and H. | Restrict to vacuum, or add matter. |
| em_026 | tier / scope | M | Fresnel derivation at tier 2. | Split. |
| em_028 | objectives | M | Vector potential and gauge are untaught. | New concept. |
| em_029 | objectives | M | The electric dipole is untaught. | New concept. |
| em_030 | scope | L | Niche topic in place of Thomson and synchrotron radiation. | Replace, or make optional. |
| em_006 | ordering | L | Method of images before the uniqueness theorem. | Move it. |
| em_011, em_025 | prerequisites | L | mech_007; linalg_003. | Swap the links. |
| em_025 | error_patterns | L | Overlapping Malus-law patterns. | Replace one. |
| em_proj_01 / 02 | project | M | Bode plots untaught; wrong required concepts. | See the Projects section. |

### Thermodynamics & statistical mechanics
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| thermo_019 / 020 / 021 (with qm_001, qm_021) | prerequisites / duplicate | H | Quantum statistics placed before quantum mechanics, with the dependency reversed; the UV catastrophe is taught twice. | Reverse the links (problem 3). |
| thermo_018 | prerequisites | M | Uses h and quantized levels before quantum mechanics. | Add qm_007, or state the h³ convention. |
| thermo_001 / 004 | prerequisites | M | Entry needs mvc_010 but reaches no mechanics. | Drop mvc_010; add mech_009 to thermo_004. |
| thermo_014 | prerequisites / error_patterns | M | Momentum not upstream; misleading speed/velocity pattern. | Add mech_012; merge patterns. |
| thermo_005 | ordering | M | Uses Cv and γ before thermo_006 defines them. | Swap the order. |
| thermo_016 | objectives | M | No Stirling's approximation or 1/T = dS/dU. | Add the objective. |
| thermo_023 | correctness | M | False requirement of weak interactions. | Replace. |
| thermo_015 | correctness | L | Mean-free-path pattern is ambiguous about fixed n versus fixed P. | Reword. |
| thermo_018 | correctness | L† | "Dimensionless" pattern; objective 3 duplicates thermo_020. | Reword to the missing-h³ error. |
| thermo_007 | ordering | L | Carnot proof before the Carnot cycle; reversibility never defined. | Move it; add the objective. |
| thermo_012, thermo_022 | error_patterns | L | Misleading pattern; duplicate pattern. | Replace. |
| thermo_proj_02 / 03 | project | M | Ising model untaught; proj_03 repeats thermo_020. | See the Projects section. |

### Quantum mechanics
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| qm_001 | prerequisites | H | Depends on thermo_020; Compton needs mech_038, which is not upstream. | em_024, thermo_017, mech_038. |
| qm_009 | prerequisites | H | Fourier transform is untaught. | Add it upstream. |
| qm_021 | prerequisites | H | Reversed link to thermo_019. | Remove it. |
| qm_011 | prerequisites | M | Complex, infinite-dimensional spaces with no foundation. | Add linalg_027 and a complex inner-product concept. |
| qm_015 | prerequisites | M | Legendre polynomials not upstream. | Add diffeq_027. |
| qm_030 | prerequisites | M | Requires identical particles; lacks measurement and tensor products. | Swap for qm_020 and a tensor-product concept. |
| qm_002 | prerequisites | M | Interference and diffraction are untaught. | Add an optics concept. |
| qm_012 | objectives | M | No measurement postulate; unitary operators untaught. | Add the objective. |
| qm_004 | objectives | M | Momentum operator and ⟨x⟩, ⟨p⟩ used before qm_012. | New concept. |
| qm_023 | scope_too_big | M | Exchange, helium and the variational method in one lesson. | Split out the variational method. |
| qm_020 | prerequisites / error_patterns | L | em_014 not upstream; duplicate pattern. | Add it; replace. |
| qm_006, qm_027, qm_003, qm_002, qm_028 | objectives / error_patterns | L | Duplicates and imprecise statements. | Reword. |
| qm_proj_01 / 03 | project | M | Finite well, linalg_015, measurement and tensor products missing. | Fix required concepts. |

### Astrophysics
| Concept | Kind | Sev | Detail | Suggestion |
|---|---|---|---|---|
| astro_012 | prerequisites | H | No gravitation, ideal gas or virial theorem upstream. | Add mech_024 and thermo_002; virial concept. |
| astro_016 | prerequisites | H | No gravitation, angular momentum or magnetism upstream. | Add mech_024, mech_018 and em_013. |
| astro_014 | prerequisites | H | No nuclear physics anywhere. | New concept. |
| astro_032 | scope_too_big | H | Three classical-test derivations in one lesson. | Split; "compute" rather than "derive". |
| astro_001 | prerequisites | M | Spherical trigonometry untaught; subject opens after 25 concepts. | See problem 15. |
| astro_022 | ordering | M† | Schwarzschild metric before the GR module. | Re-point to astro_032. |
| astro_030 | ordering | M† | Cosmology concepts used before cosmology; reverse link from astro_042. | Re-point. |
| astro_035 | objectives | M | Friedmann "from field equations" without tensors; three era solutions packed in. | Newtonian derivation; split. |
| astro_036 | ordering | M | Hubble's law after the Friedmann equations; tier-3 integrals at tier 2. | Reorder. |
| astro_007 | prerequisites | M | Saha and Boltzmann equations untaught. | New concept. |
| astro_013 | prerequisites | M | thermo_005 and blackbody not upstream. | Add them. |
| astro_018 | prerequisites / scope | M | Degenerate matter not upstream; seven stages in one lesson. | Add thermo_021; split. |
| astro_021 | prerequisites | M | No dipole radiation; no spin-down objective. | Add em_029; new objective. |
| astro_023 | duplicate / prerequisites | M | AGN repeats astro_029; Thomson cross-section and ISCO not upstream. | Merge; add links. |
| astro_024 | prerequisites | M | Spin and magnitudes not upstream. | Add qm_018 and astro_002. |
| astro_026 | prerequisites | M | Doppler and 21-cm not upstream. | Add astro_008 and astro_024. |
| astro_044 | prerequisites | M | Eclipse geometry and luminosity not upstream. | Add astro_010 and astro_005. |
| astro_046 | prerequisites | M | qm_010 irrelevant; relic freeze-out needs astro_038. | Swap. |
| astro_005 | prerequisites | M | Colour indices without magnitudes. | Add astro_002. |
| astro_002 | duplicate | M | Distance modulus duplicated in astro_003; atmospheric windows bundled in. | Merge; move. |
| astro_008 | ordering | M | Cosmological redshift taught early; weaker mech_036 anchor. | Refocus; use mech_037. |
| astro_027 | ordering | M | Uses lensing, CMB and large-scale-structure evidence before they are taught. | Limit to cluster dynamics. |
| astro_047 | objectives | M | "Discuss" objectives are hard to quiz; Multiverse appears in no objective. | Make them assessable. |
| astro_011, astro_033, astro_017 | prerequisites | L | mech_026; mech_025; astro_010. | Re-point. |
| astro_043 | prerequisites | L | Lens distances untaught; over-gated by astro_042. | Distances concept. |
| astro_041 | scope_too_big | L | Parameter extraction is project-sized. | Make it qualitative. |
| astro_006, astro_037 | error_patterns / duplicate | L | Untaught equivalent width; duplicate w patterns. | Move; merge. |
| astro_022 | correctness | L | The Newtonian R_s derivation agrees with GR only by coincidence. | Say so in the objective. |
| astro_proj_01–04 | project | M | Isochrones, polytropes, chi-squared and distances untaught; thin coverage. | See the Projects section. |
