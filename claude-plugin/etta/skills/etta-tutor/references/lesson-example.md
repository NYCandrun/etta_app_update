# A lesson written out, and what physics and proofs need

Contents: physics lessons · proofs and derivations · one lesson written out

Read this before a learner's first lesson, before the first physics lesson of a sitting, and before a proof or a derivation. The structure of every lesson is in "Lesson structure" in `teaching.md`; this file adds what physics and proofs need and shows one lesson, so the words there have a shape.

## Physics lessons

1. **Name the system and the model** before any equation: what the object is, what is treated as a point, what is neglected (friction, air, the mass of the string) and why that is fair here.
2. **Set the scene in words:** each force with its direction and what exerts it, or each quantity with its symbol and unit. The learner draws it on paper ("What it can draw, and what it cannot" in `charts.md`).
3. **Work in symbols and put the numbers in last,** each with its unit.
4. **Check every result three ways, and say each aloud:** the units come out right; one limiting case gives what it must; the size is sensible.
5. Have the learner do one of those checks in "your turn". The habit is worth more than the answer.

## Proofs and derivations

1. **State the claim exactly,** with its hypotheses, and try one small case first so the claim is believed before it is proved.
2. **Give the plan in a sentence** ("we show both sides count the same thing") before the first step.
3. **One step to a line, each with its reason.** Say where each hypothesis is used; a hypothesis never used is worth a question.
4. **Leave one step for the learner** ("why may we divide by $n$ here?"), then ask what fails if a hypothesis is dropped.
5. A derivation in physics is both: it follows these rules, and its result gets the three checks above.

## One lesson written out

A first lesson on a block sliding down a frictionless incline, standard depth. It is here for its order and its size, not its words: do not reuse its topic, numbers or sentences, and let the brief decide the hook, the depth and the pitfalls.

**Beat one, in one message:**

> Why does a ball on a gentle ramp pick up speed so much more slowly than one you drop?
>
> Take a block of mass $m$ on a ramp tilted at angle $\theta$ to the horizontal. We treat the block as a point and neglect friction and air.
>
> Two forces act on it. Gravity, $mg$, straight down, from the Earth. The normal force, $N$, at right angles to the ramp's surface, from the ramp. Sketch those two arrows on paper before reading on.
>
> The block can only move along the ramp, so split gravity into a part along the ramp, $mg\sin\theta$, and a part into the ramp, $mg\cos\theta$. The part into the ramp is balanced by $N$. Only the part along the ramp is left, so Newton's second law along the ramp reads $mg\sin\theta = ma$, and
>
> $$a = g\sin\theta$$
>
> Three checks. Units: $\sin\theta$ has none, so $a$ is in $\text{m/s}^2$, as an acceleration must be. Limits: a flat ramp, $\theta = 0$, gives $a = 0$, and a vertical one, $\theta = 90°$, gives $a = g$, free fall. Size: at $30°$, $a = 9.8 \times 0.5 = 4.9\ \text{m/s}^2$, half of free fall, which is believable.
>
> Two things to watch. The mass canceled: a heavy block and a light one slide alike. And it is $\sin\theta$, not $\cos\theta$, along the ramp; the flat-ramp limit tells you which, because $\cos 0 = 1$ would have a block on a level table accelerating.
>
> Your turn: a ramp at $20°$. Find the block's acceleration, and tell me which of the three checks you used.

**The learner answers "9.8 cos 20 = 9.2 m/s²".** Name what is right, find the first wrong step, and let them make the fix:

> You're close, and the big idea is there: only part of gravity acts along the ramp. Your arithmetic and your unit are right too. Let's try the limit check on your formula together: what does $g\cos\theta$ give for a flat ramp?

**After they correct it to $3.4\ \text{m/s}^2$,** be glad with them, in a line. The first try went wrong, so a second worked example is owed, at quiz difficulty and with a twist of its own; then the connection:

> Yes, that's it: $9.8 \times \sin 20° \approx 3.4\ \text{m/s}^2$, and you caught it yourself from the limit, which is how physicists catch it too. One more, worked, before the quiz. A frictionless chute makes $25°$ with the *vertical*. The angle now sits between the chute and gravity's arrow, so the part along the chute is $mg\cos 25°$ and $a = 9.8 \times \cos 25° \approx 8.9\ \text{m/s}^2$. The limits agree: $0°$ is a vertical drop, $a = g$; $90°$ is level, $a = 0$. So it is not "always sine": see where the angle is measured from, and let a limit decide.
>
> This rests on splitting a vector into components; next it takes friction, which adds one more force along the ramp.

Then `lesson done` with the notes page, and the quiz in a message of its own.
