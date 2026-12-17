// A residue is a call. The reader's response is already a value.
function(wording, holes=[], reader=(import 'reader.libsonnet')({}))
  assert std.isString(wording) || std.isNumber(wording) : 'Expected text or a number';
  local text = std.toString(wording);
  assert std.isArray(holes) && std.length(std.split(text, '□')) == 1 + std.length(holes)
    : 'Residue hole count differs from operand count';
  reader.interpret(text, holes)
