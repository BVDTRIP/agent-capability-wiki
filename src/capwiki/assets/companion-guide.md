# CapWiki Companion

Run `capwiki companion` to launch the optional Tk desktop console.
If Tk or a graphical display is unavailable, use the same CLI modes or `capwiki ui`.

- `capwiki companion route "accessibility keyboard navigation" --context "React" --json`
- `capwiki companion plan "repository audit"`
- `capwiki companion explicit skill-name`
- `capwiki companion catalog "database migrations"`
- `capwiki companion graph "schema"` (requires a current Graphify graph)
- `capwiki companion stats`, `capwiki companion doctor`, `capwiki companion wiki`

The companion delegates to public CLI commands, does not create another retrieval backend,
and does not automatically record usage outcomes or promote skills. Reads may record
a loaded event, not actual use. Use `--instance PATH` before the command to select another instance.

Optional guidance: `capwiki companion skills --json` returns the bundled skill directory.
Copy the desired guidance skill folders into an authorized runtime skill directory if wanted.
Existing integration ownership rules are unchanged; these optional skills are not automatically installed.
