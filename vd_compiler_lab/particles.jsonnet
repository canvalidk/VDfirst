// One axis, frame and instant. Mass in kg, acceleration in m/s², force in N.
local input() = { source: 'input' };
local Particle = import 'particle.libsonnet';

{
  A: Particle(mass=2, acceleration=input()),
  B: Particle(mass=5, acceleration=-2),
}
