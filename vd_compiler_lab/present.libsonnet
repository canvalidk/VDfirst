// The reader supplies the replacement. A reply is data, never Jsonnet source.
function(address, inputs, record) {
  interpret(text, holes):
    local show(x) =
      if std.isObject(x) && std.objectHas(x, '$ref') then x['$ref']
      else std.toString(x);
    // Leave the alternatives suspended until the reader chooses a branch.
    local conditional = text == 'if □ then □ otherwise □';
    local parts = std.split(text, '□');
    local wording = parts[0] + std.join('', [
      (if conditional && i > 0 then '□' else show(holes[i])) + parts[i + 1]
      for i in std.range(0, std.length(holes) - 1)
    ]);
    local replies = if std.objectHas(inputs, '$replies') then inputs['$replies'] else {};
    if !std.objectHas(replies, address) then
      error 'VD_PRESENT ' + std.manifestJsonMinified([address, wording, conditional])
    else
      local response = replies[address];
      // Reconstruct the stimulus even on replay, preserving its dependencies.
      assert response.before == wording : 'Changed wording at ' + address;
      local reply = response.after;
      record(['response', address, wording, reply],
             if conditional && reply == ':then' then holes[1]
             else if conditional && reply == ':else' then holes[2]
             else reply),
}
