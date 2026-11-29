const templates = {
  "no tuning": "",
  "none": "{}",
  "simple-combinations": JSON.stringify(
    {
      "block.register_en": [0, 1],
      "some_parameter_str": ["a", "b"],
    },
    null,
    2
  ),
  "list-of-combinations": JSON.stringify(
    [
      {
        min_events_per_frame: 5e3,
        max_events_per_frame: 10e3
      },
      {
        min_events_per_frame: 15e3,
        max_events_per_frame: 20e3
      }
    ],
    null,
    2
  ),
  "1x2 matrix": JSON.stringify(
    {
      "block.register_1x2_matrix": [[0, 0], [1, 1]],
    },
    null,
    2
  ),
  "function": `// JavaScript that returns the values to try: {"parameter": [values]}, or a list of those.
// Helpers: range(start, stop, step), linspace(start, stop, count), geomspace(start, stop, count)

// Every combination of these values: 2 x 5 x 3 = 30
return {
  "my_block.enable": [0, 1],
  "my_block.strength": linspace(0, 1, 5), // [0, 0.25, 0.5, 0.75, 1]
  "my_block.kernel": range(3, 9, 2),      // [3, 5, 7]
}

// Values that go together: a list of parameter sets
// return range(1, 5).map(i => ({ "my_block.min": i * 1000, "my_block.max": i * 2000 }))

// A matrix: each value is a whole matrix
// return { "my_block.gains": geomspace(1, 8, 4).map(g => [[g, 0], [0, g]]) }
`
};


export default templates;
