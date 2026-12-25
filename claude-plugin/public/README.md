# Etta

Etta is an adaptive math and physics tutor that runs inside Claude. It takes a learner from foundational algebra to university-level astrophysics, one concept at a time, in short sittings over months and years: at half an hour four days a week, one subject is the work of many months and the whole course is the work of years. Etta tells each learner what to expect at the pace they choose.

This repository holds the finished Etta plugin for Claude, the tutor skill inside it, and the packaged files for installing them.

## What Etta does

- **A full course.** 550 concepts in twelve subjects, from algebra to astrophysics, with 43 projects. Each concept unlocks only when the ones it rests on are held. The whole course is laid out under [The curriculum](#the-curriculum) below.
- **Placement.** A short check finds where to start, and a learner can test out of a topic or a whole subject at any time.
- **Lessons pitched to the learner.** Claude teaches each concept from the learner's goal, interests and recorded mistakes. "I don't get it" gets a different explanation, not the same one again.
- **Honest quizzes.** Claude writes fresh questions each time. Nothing is marked until every answer is in, and no hints are given during a quiz, so the record shows what the learner knew on their own.
- **Spaced reviews.** What has been learned comes back for review on a schedule that stretches as it sticks and tightens when it slips.
- **Progress the learner can see.** Mastery, a daily plan sized to the minutes they have, XP, streaks, badges, charts and a dashboard.

## The curriculum

One course, in order, from the number line to the cosmic microwave background.

| | |
|---|---|
| **550** concepts | each one a lesson, a quiz and a schedule of reviews |
| **12** subjects in **143** sections | every subject ends in a capstone |
| **1,650** learning objectives | three per concept: what the learner must be able to do |
| **2,221** named mistakes | the slips each concept is known for, so a wrong answer can be diagnosed |
| **1,214** prerequisite links | what must be held before a concept unlocks |
| **43** projects | longer, open-ended work that uses a subject as a whole |

### The path

Each stage is taken left to right and leads into the next. An arrow means "builds directly on".

```mermaid
flowchart TD
    subgraph S1["Stage 1: Foundations"]
        direction LR
        ALG["Algebra<br/>61 concepts"]
        TRIG["Trigonometry<br/>35 concepts"]
        PRE["Pre-Calculus<br/>33 concepts"]
        ALG --> TRIG
        TRIG --> PRE
    end
    subgraph S2["Stage 2: Calculus and higher math"]
        direction LR
        CALC["Single-Variable Calculus<br/>62 concepts"]
        MVC["Multivariable Calculus<br/>42 concepts"]
        LA["Linear Algebra<br/>35 concepts"]
        DE["Differential Equations<br/>40 concepts"]
        CALC --> MVC
        MVC --> LA
        LA --> DE
    end
    subgraph S3["Stage 3: Physics"]
        direction LR
        CM["Classical Mechanics<br/>58 concepts"]
        EM["Electromagnetism<br/>43 concepts"]
        THERMO["Thermodynamics<br/>and Statistical Mechanics<br/>30 concepts"]
        QM["Quantum Mechanics<br/>46 concepts"]
        CM --> EM
        CM --> THERMO
        EM --> QM
        THERMO --> QM
    end
    subgraph S4["Stage 4: Astrophysics"]
        direction LR
        ASTRO["Astrophysics<br/>65 concepts"]
    end
    S1 --> S2
    S2 --> S3
    S3 --> S4
```

Unlocking is decided concept by concept, not subject by subject: a concept opens as soon as the particular concepts it rests on are held. A learner who already knows a subject can test out of it through its capstone.

One exception to the order shown: the five quantum-statistics concepts of thermodynamics, and so its capstone, rest on quantum mechanics, which comes after it. They stay locked while the course moves on into quantum mechanics and open once what they rest on there is held, and a thermodynamics test-out covers the rest of the subject but never those.

### The twelve subjects

| | Subject | Concepts | | Sections | Projects |
|---|---|---:|---|---:|---:|
| 1 | **Algebra** | 61 | `███████████████████` | 15 | 4 |
| 2 | **Trigonometry** | 35 | `███████████` | 10 | 3 |
| 3 | **Pre-Calculus** | 33 | `██████████` | 7 | 3 |
| 4 | **Single-Variable Calculus** | 62 | `███████████████████` | 15 | 3 |
| 5 | **Multivariable Calculus** | 42 | `█████████████` | 12 | 3 |
| 6 | **Linear Algebra** | 35 | `███████████` | 11 | 3 |
| 7 | **Differential Equations** | 40 | `████████████` | 10 | 3 |
| 8 | **Classical Mechanics** | 58 | `██████████████████` | 15 | 3 |
| 9 | **Electromagnetism** | 43 | `█████████████` | 12 | 3 |
| 10 | **Thermodynamics and Statistical Mechanics** | 30 | `█████████` | 9 | 3 |
| 11 | **Quantum Mechanics** | 46 | `██████████████` | 12 | 3 |
| 12 | **Astrophysics** | 65 | `████████████████████` | 15 | 9 |
| | **All twelve** | **550** | | **143** | **43** |

By stage: foundations 129, calculus and higher math 179, physics 177, astrophysics 65.

### Inside each subject

Open a subject to see its sections in the order they are taught, and its projects.

**Stage 1: Foundations**

<details>
<summary><b>Algebra</b> · 61 concepts · 15 sections · 4 projects</summary>

Foundation of mathematical reasoning. Covers the real number system, variables, equations, inequalities, polynomials, rational and radical expressions, the Pythagorean theorem and distance, functions, quadratics, and complex numbers.

Builds on nothing: this is where the course starts.

| | Section | Concepts |
|---:|---|---|
| 1 | Numbers and Operations | `█████` 5 |
| 2 | Variables and Expressions | `████` 4 |
| 3 | Linear Equations | `█████` 5 |
| 4 | Inequalities | `████` 4 |
| 5 | Graphing Linear Functions | `█████` 5 |
| 6 | Systems of Equations | `█████` 5 |
| 7 | Exponents and Polynomials | `█████` 5 |
| 8 | Factoring | `██████` 6 |
| 9 | Rational Expressions | `████` 4 |
| 10 | Radicals | `████` 4 |
| 11 | The Pythagorean Theorem and Distance | `██` 2 |
| 12 | Functions | `█████` 5 |
| 13 | Quadratic Equations | `█████` 5 |
| 14 | Mathematical Proof | `█` 1 |
| 15 | Capstone | `█` 1 |

Projects:

- Derive the Quadratic Formula
- Break-Even Analysis for a Small Business
- Cryptography with Function Composition
- Projectile Motion Investigation

</details>

<details>
<summary><b>Trigonometry</b> · 35 concepts · 10 sections · 3 projects</summary>

Study of triangle relationships and periodic functions. Covers right-triangle trigonometry, the unit circle, trigonometric functions and their graphs, identities, equations, the laws of sines and cosines, spherical triangles, polar coordinates, complex numbers in trigonometric form, and vectors.

Builds directly on: Algebra.

| | Section | Concepts |
|---:|---|---|
| 1 | Angles and Their Measure | `████` 4 |
| 2 | Right Triangle Trigonometry | `████` 4 |
| 3 | The Unit Circle | `███` 3 |
| 4 | Graphs of Trigonometric Functions | `████` 4 |
| 5 | Trigonometric Identities | `██████` 6 |
| 6 | Inverse Trigonometric Functions | `███` 3 |
| 7 | Oblique and Spherical Triangles | `████` 4 |
| 8 | Polar Coordinates and Complex Numbers | `███` 3 |
| 9 | Vectors | `███` 3 |
| 10 | Capstone | `█` 1 |

Projects:

- Mapping a Terrain with Triangulation
- Modeling Daylight Hours with Sinusoidal Functions
- Prove the Angle Addition Formulas Geometrically

</details>

<details>
<summary><b>Pre-Calculus</b> · 33 concepts · 7 sections · 3 projects</summary>

Bridge between algebra, trigonometry and calculus. Covers advanced function analysis, polynomial and rational functions, exponential, logarithmic, and logistic functions, sequences and series, counting and probability, conic sections, parametric equations, nonlinear systems, and an informal introduction to limits.

Builds directly on: Trigonometry.

| | Section | Concepts |
|---:|---|---|
| 1 | Advanced Function Analysis | `████` 4 |
| 2 | Polynomial and Rational Functions | `█████` 5 |
| 3 | Exponential and Logarithmic Functions | `█████` 5 |
| 4 | Sequences, Series, Counting, and Probability | `██████` 6 |
| 5 | Conic Sections, Parametric Equations, and Nonlinear Systems | `████████` 8 |
| 6 | Introduction to Limits | `████` 4 |
| 7 | Capstone | `█` 1 |

Projects:

- Modeling Epidemics with Exponential and Logistic Growth
- Conic Sections in Orbital Mechanics
- Infinite Series Paradoxes: Zeno to Fractals

</details>

**Stage 2: Calculus and higher math**

<details>
<summary><b>Single-Variable Calculus</b> · 62 concepts · 15 sections · 3 projects</summary>

The mathematics of change. Covers limits, derivatives, integrals, and their applications, from rates of change and optimization to area, volume, and the Fundamental Theorem of Calculus, together with parametric and polar curves, probability densities, infinite series, and Taylor series.

Builds directly on: Pre-Calculus.

| | Section | Concepts |
|---:|---|---|
| 1 | Limits and Continuity | `████` 4 |
| 2 | The Derivative | `████` 4 |
| 3 | Differentiation Rules | `█████` 5 |
| 4 | Exponential and Logarithmic Derivatives | `███` 3 |
| 5 | Applications of the Derivative I | `████` 4 |
| 6 | Applications of the Derivative II | `█████` 5 |
| 7 | Antiderivatives and the Definite Integral | `███` 3 |
| 8 | The Fundamental Theorem of Calculus | `███` 3 |
| 9 | Integration Techniques I | `████` 4 |
| 10 | Integration Techniques II | `███` 3 |
| 11 | Applications of Integration I | `██████` 6 |
| 12 | Applications of Integration II | `██████` 6 |
| 13 | Infinite Sequences and Series | `██████` 6 |
| 14 | Power Series and Taylor Series | `█████` 5 |
| 15 | Capstone | `█` 1 |

Projects:

- The Brachistochrone Problem
- Building a Numerical Integrator
- Computing π with Infinite Series

</details>

<details>
<summary><b>Multivariable Calculus</b> · 42 concepts · 12 sections · 3 projects</summary>

Extension of calculus to functions of several variables. Covers partial derivatives, multiple integrals, vector calculus, and the fundamental theorems of Green, Stokes, and the Divergence Theorem, with the Laplacian and vector operators in cylindrical and spherical coordinates.

Builds directly on: Single-Variable Calculus.

| | Section | Concepts |
|---:|---|---|
| 1 | Vectors and the Geometry of Space | `██████` 6 |
| 2 | Vector-Valued Functions | `████` 4 |
| 3 | Partial Derivatives | `█████` 5 |
| 4 | Applications of Partial Derivatives | `████` 4 |
| 5 | Multiple Integrals | `█████` 5 |
| 6 | Triple Integrals | `████` 4 |
| 7 | Vector Fields | `████` 4 |
| 8 | Green's Theorem | `██` 2 |
| 9 | Surface Integrals | `██` 2 |
| 10 | Stokes' Theorem and the Divergence Theorem | `███` 3 |
| 11 | Vector Operators in Physics | `██` 2 |
| 12 | Capstone | `█` 1 |

Projects:

- Satellite Coverage: Nearest Ground Point and Visible Area
- Verifying the Divergence and Stokes' Theorems on Model Fields
- Center of Mass of a Variable-Density Solid

</details>

<details>
<summary><b>Linear Algebra</b> · 35 concepts · 11 sections · 3 projects</summary>

Study of vector spaces, linear transformations, matrices, and their applications. Covers systems of linear equations, determinants, eigenvalues, orthogonality, diagonalization, the singular value decomposition, complex Hermitian and unitary matrices, and index notation for tensors.

Builds directly on: Multivariable Calculus.

| | Section | Concepts |
|---:|---|---|
| 1 | Systems of Linear Equations and Matrices | `█████` 5 |
| 2 | Determinants | `███` 3 |
| 3 | Vector Spaces | `████` 4 |
| 4 | Linear Transformations | `████` 4 |
| 5 | Eigenvalues and Eigenvectors | `████` 4 |
| 6 | Orthogonality | `████` 4 |
| 7 | Symmetric Matrices and Quadratic Forms | `███` 3 |
| 8 | Singular Value Decomposition | `██` 2 |
| 9 | Abstract Vector Spaces and Function Spaces | `██` 2 |
| 10 | Numerical Linear Algebra | `███` 3 |
| 11 | Capstone | `█` 1 |

Projects:

- Image Compression with the SVD
- Google PageRank as a Markov Chain
- Polynomial Curve Fitting with Least Squares

</details>

<details>
<summary><b>Differential Equations</b> · 40 concepts · 10 sections · 3 projects</summary>

Study of equations involving derivatives. Covers first-order and second-order ODEs, systems of differential equations, Laplace transforms, series solutions, Fourier series and transforms, and the heat, wave, and Laplace equations, with applications to science and engineering.

Builds directly on: Linear Algebra.

| | Section | Concepts |
|---:|---|---|
| 1 | Introduction to Differential Equations | `███` 3 |
| 2 | First-Order ODEs: Analytic Methods | `████` 4 |
| 3 | Applications of First-Order ODEs | `█████` 5 |
| 4 | Second-Order Linear ODEs | `████` 4 |
| 5 | Applications of Second-Order ODEs | `███` 3 |
| 6 | The Laplace Transform | `████` 4 |
| 7 | Systems of Differential Equations | `█████` 5 |
| 8 | Series Solutions | `████` 4 |
| 9 | Fourier Series and Partial Differential Equations | `███████` 7 |
| 10 | Capstone | `█` 1 |

Projects:

- Predator-Prey Dynamics (Lotka-Volterra)
- Designing a Shock Absorber
- Solving an RLC Circuit with Laplace Transforms

</details>

**Stage 3: Physics**

<details>
<summary><b>Classical Mechanics</b> · 58 concepts · 15 sections · 3 projects</summary>

The physics of motion and forces. Covers Newtonian mechanics, energy, momentum, rotational dynamics, oscillations, fluids, waves, gravitation, the Lagrangian and Hamiltonian formulations, and special relativity.

Builds directly on: Differential Equations.

| | Section | Concepts |
|---:|---|---|
| 1 | Kinematics in One and Two Dimensions | `█████` 5 |
| 2 | Newton's Laws of Motion | `████` 4 |
| 3 | Work, Energy, and Conservation Laws | `████` 4 |
| 4 | Momentum and Collisions | `████` 4 |
| 5 | Rotational Kinematics and Dynamics | `██████` 6 |
| 6 | Oscillations | `██████` 6 |
| 7 | Fluids | `██` 2 |
| 8 | Waves | `███` 3 |
| 9 | Gravitation | `██████` 6 |
| 10 | Non-Inertial Frames and Fictitious Forces | `██` 2 |
| 11 | Rigid Body Dynamics | `██` 2 |
| 12 | Lagrangian Mechanics | `█████` 5 |
| 13 | Hamiltonian Mechanics | `███` 3 |
| 14 | Special Relativity | `█████` 5 |
| 15 | Capstone | `█` 1 |

Projects:

- Simulating the Three-Body Problem
- Analyzing a Gyroscope with Lagrangian Mechanics
- Relativistic Particle Collider Analysis

</details>

<details>
<summary><b>Electromagnetism</b> · 43 concepts · 12 sections · 3 projects</summary>

The physics of electric and magnetic fields and their interactions with matter. Covers electrostatics, magnetostatics, fields in matter, electromagnetic induction, circuits, Maxwell's equations, electromagnetic waves, optics, and radiation.

Builds directly on: Classical Mechanics.

| | Section | Concepts |
|---:|---|---|
| 1 | Electrostatics: Charges and Fields | `█████` 5 |
| 2 | Electrostatics: Energy, Conductors, and Dielectrics | `█████` 5 |
| 3 | Electric Currents and DC Circuits | `██` 2 |
| 4 | Magnetostatics | `█████` 5 |
| 5 | Electromagnetic Induction | `███` 3 |
| 6 | AC Circuits | `███` 3 |
| 7 | Maxwell's Equations | `███` 3 |
| 8 | Electromagnetic Waves | `███` 3 |
| 9 | Electromagnetic Waves in Matter | `████` 4 |
| 10 | Optics | `███` 3 |
| 11 | Electromagnetic Radiation | `██████` 6 |
| 12 | Capstone | `█` 1 |

Projects:

- Designing an RLC Band-Pass Filter
- Deriving the Radiation Pattern of a Half-Wave Antenna
- Verifying Maxwell's Equations for a Charging Capacitor

</details>

<details>
<summary><b>Thermodynamics and Statistical Mechanics</b> · 30 concepts · 9 sections · 3 projects</summary>

The physics of heat, temperature, energy, and entropy. Covers the laws of thermodynamics, thermodynamic potentials, kinetic theory, and an introduction to statistical mechanics.

Builds directly on: Classical Mechanics.

| | Section | Concepts |
|---:|---|---|
| 1 | Temperature and the Zeroth Law | `████` 4 |
| 2 | The First Law of Thermodynamics | `███` 3 |
| 3 | The Second Law and Entropy | `████` 4 |
| 4 | Thermodynamic Potentials | `████` 4 |
| 5 | Kinetic Theory of Gases | `███` 3 |
| 6 | Introduction to Statistical Mechanics | `█████` 5 |
| 7 | Quantum Statistics | `████` 4 |
| 8 | The Third Law and Low-Temperature Physics | `██` 2 |
| 9 | Capstone | `█` 1 |

Projects:

- Analyzing a Real Engine Cycle
- Monte Carlo Simulation of the Ising Model
- The Stefan-Boltzmann Law from Planck's Distribution, Applied to the Sun and the CMB

</details>

<details>
<summary><b>Quantum Mechanics</b> · 46 concepts · 12 sections · 3 projects</summary>

The physics of the very small. Covers wave-particle duality, the Schrodinger equation, quantum states in Hilbert space, angular momentum, spin, identical particles, perturbation theory, entanglement, and an introduction to nuclear physics.

Builds directly on: Electromagnetism and Thermodynamics and Statistical Mechanics.

| | Section | Concepts |
|---:|---|---|
| 1 | Foundations of Quantum Mechanics | `████` 4 |
| 2 | The Schrodinger Equation | `█████` 5 |
| 3 | One-Dimensional Potentials | `███████` 7 |
| 4 | Formalism of Quantum Mechanics | `████` 4 |
| 5 | Quantum Mechanics in Three Dimensions | `████` 4 |
| 6 | Spin and Addition of Angular Momentum | `███` 3 |
| 7 | Identical Particles | `███` 3 |
| 8 | Time-Independent Perturbation Theory | `█████` 5 |
| 9 | Time-Dependent Perturbation Theory and Transitions | `███` 3 |
| 10 | Entanglement and Quantum Information | `████` 4 |
| 11 | Nuclear Physics | `███` 3 |
| 12 | Capstone | `█` 1 |

Projects:

- Numerical Solution of the 1D Schrodinger Equation
- Computing the Hydrogen Spectrum with Perturbation Theory
- Quantum Teleportation Protocol

</details>

**Stage 4: Astrophysics**

<details>
<summary><b>Astrophysics</b> · 65 concepts · 15 sections · 9 projects</summary>

The physics of the universe. Covers stellar structure and evolution, compact objects, galaxies, cosmology, and the application of all prior physics and mathematics to understanding celestial phenomena.

Builds directly on: Quantum Mechanics.

| | Section | Concepts |
|---:|---|---|
| 1 | Observational Foundations | `██████` 6 |
| 2 | Radiation and Spectra | `██████` 6 |
| 3 | Binary Stars and Stellar Masses | `███` 3 |
| 4 | Stellar Structure | `█████` 5 |
| 5 | Stellar Evolution | `████████` 8 |
| 6 | General Relativity for Astrophysics | `█████` 5 |
| 7 | Compact Objects: White Dwarfs and Neutron Stars | `████` 4 |
| 8 | The Interstellar Medium | `██` 2 |
| 9 | The Milky Way Galaxy | `██` 2 |
| 10 | Galaxies | `████` 4 |
| 11 | Cosmology: The Expanding Universe | `███████` 7 |
| 12 | The Early Universe | `███` 3 |
| 13 | CMB Anisotropies and Structure Formation | `████` 4 |
| 14 | Frontiers of Astrophysics | `█████` 5 |
| 15 | Capstone | `█` 1 |

Projects:

- Building an HR Diagram from Stellar Data
- Modeling Stellar Structure with the Lane-Emden Equation
- Measuring the Hubble Constant from Simulated Supernova Data
- Extracting Cosmological Parameters from the CMB Power Spectrum
- Weighing Jupiter from Its Moons
- The Distance to Andromeda by Two Methods
- Fitting a Galaxy Rotation Curve for Its Dark Matter Halo
- Characterizing an Exoplanet from Radial-Velocity and Transit Data
- Testing General Relativity with the Binary Pulsar

</details>

### What one concept holds

Every one of the 550 concepts is written out the same way. This is "The Chain Rule", from Single-Variable Calculus:

| | |
|---|---|
| **Rests on** | Product and Quotient Rules; Derivatives of Trigonometric Functions; Combined Transformations and Decomposing Functions |
| **The learner must be able to** | 1. State and apply the chain rule for composite functions<br/>2. Differentiate nested compositions requiring multiple applications of the chain rule<br/>3. Combine the chain rule with product, quotient, and trigonometric differentiation rules |
| **Mistakes it is known for** | - forgets chain rule inner derivative<br/>- applies chain rule to non composite functions<br/>- stops after one layer in nested compositions<br/>- confuses chain rule with product rule |

Claude writes the lesson and the quiz questions fresh from these each time, and the engine uses them to decide what unlocks and what a wrong answer says about the learner.

## How it works

Two parts share the work:

- **Claude does the teaching:** explaining, writing questions, judging written answers and diagnosing mistakes.
- **A bundled engine does everything that must be exact.** It is a plain Python program (standard library only, with no network code) that grades objective answers and keeps mastery, the review schedule, what is unlocked, XP, and the learner's record. Claude asks the engine and relays what it says; it never works these out itself.

The learner's record can live in either of two places, or both kept in step:

- **A folder on their own device,** in plain files they can read, copy, back up or delete.
- **A private page in their Claude account,** so the same record can be used from a phone, the web and a computer.

## Use it

**The quickest way: open a Claude Code session in this repository and say hello.** The `CLAUDE.md` file starts the tutor; nothing needs installing.

To install it instead, use the files in the `downloads` folder. Whichever way you choose, "Code execution and file creation" must be on under Settings > Capabilities (newer layouts call it "Create and edit files").

**Cowork (the Claude desktop app).** Open Plugins in the sidebar, choose Add, then Upload plugin, and pick `downloads/etta-plugin.zip`. Turn it on and start a new session. Commands are typed as `/etta:today`, `/etta:setup` and so on.

**Claude Code.**

```
/plugin marketplace add NYCandrun/etta
/plugin install etta@etta-plugins
```

**A claude.ai chat.** From a browser on a computer, go to Customize > Skills, press +, then Create skill > Upload a skill, and pick `downloads/etta-tutor.skill`. If the form refuses the `.skill` ending, rename the file to end in `.zip`. This is the tutor on its own, without the `/etta:` commands: ask in plain words, for example "teach me calculus".

Then say what you want ("teach me calculus", "quiz me", "what should I study today?", "I already know trigonometry, can I skip ahead?"). The plugin's own guide, `etta/README.md`, lists the commands and says more about where your record is kept.

## What is in this repository

| Path | What it is |
|---|---|
| `CLAUDE.md` | Read by Claude at the start of a session here: starts the tutor and gives the context |
| `index.md` | Every folder and file, and what each is for |
| `etta/` | The plugin: the tutor skill, eight commands and two helper agents |
| `etta/skills/etta-tutor/` | The tutor skill: instructions, reference guides, the engine and the curriculum |
| `downloads/` | The packaged files for installing by upload |
| `.claude-plugin/marketplace.json` | Lets Claude Code install the plugin straight from this repository |

## Where things stand

- This is version {{version}}. The middle number counts the published revisions of this repository, so it goes up by one with every update.
- The engine passes its full test suite, about {{tests}} tests. They run on Linux (Ubuntu), on Python 3.8 and on a current Python. Running the engine directly on Windows or macOS, which only Claude Code on such a computer does, is not yet tested.
- The tests, the build and release tools, the curriculum's source files and the design documents are kept in a separate development repository, `NYCandrun/etta_app_update` (it may not be open to you), and this repository is written from it at each release. The notes in the engine's code do not depend on any of them.
- Version 1.19 repairs faults found in 1.18, most of them older than it; each was shown on 1.18 before anything was changed. A lesson page corrected after the lesson had already reached the shared record is no longer dropped, and two corrections in one sitting no longer put the same text on the page twice. A page correction that could not be saved puts the old page back. `quiz review` shows no score until the result it belongs to is saved. An import is refused in a folder that already holds the learner's notes, preferences or requests, which it used to replace without a word, and an export stops when a file disappears while it is being written. An answer that is exactly the key is no longer marked wrong because a rounded calculation lost part of it (`(10^16 + 2.5) - 10^16` for 2.5). Two cases remain in which the page of a lesson can hold an older text beside the corrected one; the learner is told that it holds both. The changes pass the tests and were read by a reviewer who had not written them.
- Version 1.18 changes only the notes in the engine's code (its comments and descriptions), and its version number. Notes that were wrong or out of date are corrected, long ones are shorter, and none of them cites a document that is not here. A comparison of the compiled code finds no other difference from 1.17, so everything Etta does is as it was.
- Version 1.17 was a small release that changed how a few fill-in answers are graded. The owner reported two faults in 1.16, and the review of their repairs found two more. An answer whose exact value is not the key's is no longer credited because a rounded calculation makes them look equal: `(10^16 + 2.5) - 10^16` is 2.5, and was credited for 2. The question typed back is no longer credited because its parentheses stand elsewhere (`3/(8)` for "Write 3/8 as a decimal") or because the prompt writes it in LaTeX: it goes to the tutor to judge, within limits that the development ledger names, and so does an answer that is a value the prompt itself shows. The note the tutor gets on such an answer says that it equals the key only when that was checked, and a power too large to calculate no longer stops a quiz on Python 3.8. The changes pass the tests and were read by reviewers who had not written them. None of 1.17, 1.18 and 1.19 has yet been used in a real sitting.
- Version 1.16 was a round of fixes that followed two outside audits of version 1.15. The first found 23 faults in what the engine does, each shown by a small program; all 23 were reproduced before anything was changed, and all but one are fixed, a few of them within limits that the development ledger names (the one left open: two quizzes on one topic begun in the same second on two devices can still leave one quiz file). The fixes pass the tests, and each area was then read by a reviewer who had not written it, whose findings were repaired too.
- Versions 1.15 to 1.19 read each other's records and export files; 1.15 knows nothing of what 1.16 added, such as which page a lesson saved. None of them reads a record or an export file made before 1.15: the engine says so and leaves the old record exactly as it is, and the learner starts a new record.
- If you used version 1.15: back up by copying the whole Etta folder, or export where the whole folder is connected, because an export made from part of a folder now says what it lacks and is named `-incomplete`. After an import that failed, use a new, empty folder: an import cut short under 1.15 cannot be finished under a later version in the same folder, and the engine says so.
- The teaching is checked by playing whole conversations between a tutor that has the plugin and a simulated learner, 36 at a time. The check was last played on version 1.16 (development commit `3166184`, model Claude Opus); it has not been played on 1.17, whose changes are in the grading of fill-in answers, or on 1.18 or 1.19. In every conversation the tutor ran one engine command at a time, no answer key was shown during a quiz, and every record ended in good order; no wrong mathematics or physics was found. Three faults remain, the first two as on 1.15: when the app refuses a command the tutor still tells the learner about it and asks before trying again; the first welcome still describes how long the course takes; and the tutor picked up a British word in 6 of the 36 conversations, including all 3 with a learner who writes British English (3 of 36 on 1.15). The conversations cover lessons, quizzes, reviews and setup; they do not cover imports, corrections of a lesson page or the shared record, which is where most of 1.16's changes are.
- Keeping one record across devices has been run once against Claude's real artifact store, with a simulated learner. The checks its design lists for a real phone have not yet been carried out and written down.
- The owner has run Etta on a phone and in Cowork. No other learner has used it yet.
- Study in one chat or on one device at a time, and finish a sitting before starting another. When two are open at once, the work of the one saved second is added on top of the other's, and a quiz from it may not carry over.
- If you use Etta in more than one place, update it everywhere. An older version may be unable to open a record or an export file saved by a newer one, and where it can open one it knows nothing of what the newer version added. Versions before 1.15 and the versions from 1.15 on do not read each other's records or export files at all: each refuses the other's and leaves it as it is.

## License

No license has been chosen yet. Until one is added, the usual copyright rules apply: you may read this repository, but it does not give you the right to copy, change or redistribute it.
