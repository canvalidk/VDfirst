// These are the only two operations the VD translation asks of a reader.
local symbolic(x) = std.isObject(x) && (std.objectHas(x, '$ref') || std.objectHas(x, '$op'));
local binary = {
  '□ equals □': function(a, b) a == b,
  '□ is less than □': function(a, b) a < b,
  '□ plus □': function(a, b) a + b,
  '□ minus □': function(a, b) a - b,
  '□ times □': function(a, b) a * b,
  '□ divided by □': function(a, b) a / b,
};

function(choices) {
  pick(word, arguments, labels):
    if std.objectHas(choices, word) then choices[word]
    else if std.length(labels) == 1 then labels[0]
    else error 'Choose a definition of ' + word + ' from ' + std.toString(labels),

  interpret(text, holes):
    if text == '□' then holes[0]
    else if std.length(holes) == 0 && text != '' && std.stripChars(text, '0123456789') == '' then
      std.parseInt(text)
    else if text == 'if □ then □ otherwise □' then
      if symbolic(holes[0]) then error 'Cannot choose a branch with an unresolved condition'
      else if holes[0] then holes[1] else holes[2]
    else if std.objectHas(binary, text) then
      if symbolic(holes[0]) || symbolic(holes[1]) then
        { '$op': text, args: holes }
      else binary[text](holes[0], holes[1])
    else error 'Unrecognised residue: ' + text,
}
