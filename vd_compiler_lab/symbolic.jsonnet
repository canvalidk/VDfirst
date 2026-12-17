local Particle = import 'particle.libsonnet';
local input() = { source: 'input' };

{
  A: Particle(mass=2, acceleration=input()),
  B: Particle(mass=5),
  C: Particle(mass=5, acceleration=-2),
}
