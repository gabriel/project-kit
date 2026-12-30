# @NAME@

Run `mise install`, then `mise build`. Use `mise dev` to open the project in
Xcode. Edit `project.yml` and run `mise setup` to regenerate the Xcode project.
The SwiftUI app lives in `App/`. Put shared logic in `Core/` and run its tests
with `mise test`. Debug builds use a separate bundle identifier.

The app's bundle ID is `@BUNDLE_ID@`. Use your own registered ID for distribution.
Keep keys, passwords and local signing settings out of Git.
