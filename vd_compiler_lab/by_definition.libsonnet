function(choices)
  (import 'reader.libsonnet')(choices) + {
    pick(word, arguments, labels):
      if labels == ['zero', 'positive'] then
        if arguments[0] == 0 then 'zero'
        else if arguments[0] > 0 then 'positive'
        else error 'Expected a natural number'
      else super.pick(word, arguments, labels),

    interpret(text, holes):
      if text == 'one less than □' then holes[0] - 1
      else super.interpret(text, holes),
  }
