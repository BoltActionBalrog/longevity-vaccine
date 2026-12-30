# Longevity Vaccine — Changelog

## 1.0.4

### Thinker Mod
- Longevity Vaccine now supports Thinker Mod 5.6.2. Updating Longevity Vaccine will offer to update your Thinker version. If you would like to install Thinker but don't have it yet, run the Longevity Vaccine installer by hand. The Long Range Fire and Artillery Duel fixes keep working under it. Credit to matikij.

### UI fixes
- The unit row at the bottom of the HUD console can no longer lose its gold frame line after closing certain menus.
- The HUD console can no longer keep a stray edge of the base screen after a window slides shut at certain resolutions.
- The HUD console's gold frame lines, panel frames and MENU/COMMLINK buttons now line up and keep an even thickness at every resolution. Parts of them are no longer missing.
- With a report screen open (F2 - F8), the console no longer shows a doubled frame line at certain resolutions.

### Base-game fixes
- Fixed cases where clients in a network game could sometimes disagree about which alien sea units spawned, and what was being built in an AI-controlled base with no units garrisoned.
- Fixed a network game freezing when an artillery unit was set to Automate Unit or Place Unit On Alert next to an empty enemy square.
- Automated and AI artillery no longer skips its first bombardment after you start the game and load a save; in the base game this could also keep the turn from ending.
- The base screen's production box no longer shows a stray dot at its top-left corner.
- The HUD's panel frames no longer turn green after you close one of the F2 to F8 report screens.

### Linux (Wine / Proton)
- Scrolling the map by moving the pointer to the edge of the screen or window no longer freezes the game under Proton. Credit to matikij.

## 1.0.3

### Thinker Mod
- Longevity Vaccine now supports Thinker Mod 5.6, and updating installs it.
- With Thinker Mod, Cloaked Transport Hides Its Cargo is greyed out ("Unavailable under Thinker") because of compatibility restrictions.
- For the same reason, with Thinker Mod a Geosynchronous Survey Pod detects cloaked enemies only on the nine squares around its base that the base game uses, instead of anywhere in the base's radius.
- The Planetary Council no longer crashes beside Thinker Mod development builds.

### Base-game fixes
- Uranium and geothermal art no longer leaves stray pieces floating in the water beside a coast.

### UI fixes
- Windows' own Save and Load dialogs now open in front of the game instead of hidden behind it, where the game froze until you pressed Alt+F4. The game uses them when WindowsFileBox=1 is set in Alpha Centauri.ini (in place of its own file picker), when it saves from some screens away from the map, and for the scenario editor's map save.
- Story interlude text now wraps in a readable column on widescreen and ultrawide screens instead of running across most of the screen.

### Mod settings
- With AI Cannot See Cloaked Units on, your undetected cloaked and submarine units still let rival factions move past them without giving themselves away through zone of control, but native life is held by their zone of control again, as in the base game.

## 1.0.2

### Updates
- Updating in-game now adds PRACX's grey unworked-tile yields and the portraits guide. The in-game update to 1.0.1 left them out.

## 1.0.1

### Cinematics
- The optional HD Cinematics pack is now Z2k Retro's HD Cinematics (https://www.youtube.com/@Z2KRetroGaming, https://www.youtube.com/@Z2kRetroVideo): new upscales of all 61 movies at a smoother 30 frames per second. May perform worse on slower PCs.

### Mod settings
- New Hide Move Line setting for the Modern Control Set hides the move line that follows the pointer. The line still shows while you hold Ctrl or place waypoints.
- Longevity Preferences now has two pages, switched with a yellow More / Back button.
- Settings that don't apply right now show unchecked as well as greyed out.
- Warning Preferences' second page no longer leaves four of its rows drawn over Longevity Preferences.
- Longevity Mod Preferences is now called Longevity Preferences.

### UI fixes
- The end-of-game Planetary Archives screen and the end-game replay both now scale to your resolution.
- Tutorial buttons, multiplayer lobby chat, the multiplayer turn clock, the COMMLINK panel's "NO CONTACTS" and the Preferences window's More and Back buttons now use the game's original fonts at every resolution.

### Thinker Mod
- If the game is running a different version of Thinker Mod from the one Longevity Vaccine was made for, it now tells you at startup and can open the installer to install the matching version. Until then, the parts of Longevity Vaccine that depend on Thinker Mod are switched off and greyed out in Preferences.
- When a Longevity Vaccine update needs a different Thinker Mod, the game's update offer now updates both together.
- With Thinker Mod, the game now offers available updates at the main menu and at the start of your turn. In 1.0.0 the offer never appeared under Thinker.
- With Thinker Mod, a captured base's PSYCH tab shows Thinker Mod's "Captured Base: N turns" countdown again. In 1.0.0 it was missing.
- With Thinker Mod, the in-game MENU button no longer turns coarsely banded after you start a game by choosing your faction (Make Random Map and the other setup routes).

### Linux (Wine / Proton)
- The game no longer crashes at launch under Wine or Proton when a ddraw DLL override is set. GOG's bundled DDrawCompat ddraw.dll does not support Wine and crashed it, so the installer now sets it aside on Linux; uninstalling puts it back (a GOG and Wine bug).

### Base-game fixes
- An AI probe team that frees a leader held by another faction now frees that leader, instead of resetting a living faction (usually the player). If the captive was yours, you are told who took them, rather than being told you liberated them yourself; that message is also corrected under Thinker Mod.
- A faction whose leader is freed by a probe team now lands on open ground chosen from the whole map, instead of sometimes appearing in the sea or on top of another faction's base when the map is crowded.
- A probe team with no home base that frees a captured leader no longer damages an unrelated unit.
- The Design Workshop opened from a base no longer shows a stray, dead scroll arrow over its unit row.
- Long Range Fire at an empty square no longer sends the firing unit into an artillery duel it could not win (a base-game bug that Thinker Mod had worked around by switching the duel off). When enemy artillery in range returns fire, you now see a message and fight a fair Artillery Duel. Artillery of factions you are not at war with, enemy artillery sharing a square with their units, and enemy artillery in a base no longer stop the bombardment. Undetected cloaked or submerged units nearby are ignored.
- Long Range Fire now asks first, like any other attack, when the unit has fractional movement left and would fight an Artillery Duel at reduced strength.
- AI factions now notice a cloaked or submerged unit that attacks them, as human players always have.
- The end-game replay map no longer draws its bottom row of tiles off to the side, or leaves out its top rows.

### PRACX fixes
- The mouse wheel now scrolls the Design Workshop's unit row (up moves it left, down moves it right, as it already did with Thinker Mod)
- In the Design Workshop or the Datalinks opened from a base, the mouse wheel no longer zooms the map.
- PRACX's Preferences: Esc now closes it even after you have clicked something in it, and under Wine or Proton (Linux) closing it no longer leaves mouse-wheel zoom and drag scrolling on the map dead (Wine hands keyboard focus back differently from Windows).
- PRACX's "Show Unworked City Resources" (or holding Shift on a base's resource map) now shows the grey yields of unworked tiles, and the Alt+T map views have their colour keys. GOG's Planetary Pack installs PRACX without PRACX's icon art, so on GOG both drew nothing.

## 1.0.0 -- 2026-11-08

### High-resolution UI scaling
- The entire interface now scales to your resolution instead of staying at its original size.
- The F4 report's base-locator blink is drawn at twice its scaled size, so it is easy to spot.

### Leader portraits
- Leader portraits and other pictures are enlarged smoothly instead of as blocks, with even scanlines.
- You can replace leader and native-life portraits with your own images in the game's `portraits` folder.
- New optional pack: Turovetsky's HD Portrait Pack replaces all 14 leader portraits with AI-remastered art (https://www.youtube.com/@Turovetsky, https://x.com/turovetsky).

### Display modes
- New Fullscreen, Borderless and Windowed modes, switchable in Longevity Mod Preferences or with Alt+Enter.
- The game no longer switches your monitor's resolution, so the screen doesn't black out or flicker when the game starts, after a cinematic or when you Alt+Tab.
- Windowed play is now smooth at any resolution, with sharp text.
- Dragging and edge-scrolling the map is now smooth at high resolutions.

### Mod settings
- New Longevity Mod Preferences tab in the Preferences window for the mod's settings.
- A Base Font Size slider sets how large the map's base names and their current production names grow.
- New optional Modern Control Set: right-click to move, left-click to select, with a move line that follows the pointer and Ctrl+right-click waypoints. It is off by default.
- Two optional camera settings stop the map from recentering when you click a square, open a base or close one.
- A Drag Hold Time slider sets how long you hold the mouse on the map before a move starts, so slow clicks no longer turn into accidental moves.
- The cloaking and air-drop changes each have a switch in Longevity Mod Preferences.
- You can choose whether the right or middle mouse button pans the map, or turn panning off. With the Modern Control Set, Right-Click Drags to Move keeps the original hold-and-drag move.
- Constrain Mouse to Window in Longevity Mod Preferences turns off Fullscreen's pointer hold.
- Longevity Mod Preferences has switches for your own portraits and for portrait scanlines.

### Updates
- The mod checks for updates at startup and offers to install them, with the optional packs offered separately. You can turn the check off in Longevity Mod Preferences.

### Thinker Mod
- Works with Thinker Mod 5.5, and Thinker's own interface scales with the rest of the game. Install into the Thinker folder and keep starting thinker.exe as before.
- The game warns once at startup if the folder holds a Thinker Mod version this release does not support.
- Under Thinker Mod, the base screen's SUPPORT tab shows the standard support map, scaled to your resolution. Thinker's zoomable support view is not scaled, so at high resolutions it showed a tiny unit in an empty panel.

### Cinematics
- Movies now play inside the game window at your resolution, with no resolution switch and no external player. Esc or a click skips them.
- New optional pack: all 61 movies AI-upscaled to 4x resolution.

### Multiplayer
- Two PCs on the same home network now find each other's TCP/IP multiplayer games on routers without NAT loopback. This was a Windows DirectPlay bug.
- The multiplayer "No Time Control" readout no longer flashes black when the mouse moves over it. This was an original-game bug.

### Windows 7 Compatibility
- Runs on Windows 7 SP1 with update KB2533623.
- Windows 7 is a lightly tested platform. Please submit any issues to GitHub via the website.

### Base-game fixes
- Cloaking Device and Deep Pressure Hull now hide units from computer players. Hidden units no longer show through go-to routes or withdrawal demands, a transport's cargo no longer gives it away, and a red mark shows which of your cloaked units have been spotted. This also works with Thinker Mod.
- Undetected cloaked and submarine units no longer exert a zone of control that gives them away.
- A Geosynchronous Survey Pod now lets units detect cloaked enemies anywhere in its base's radius, not just on nine specific squares around the base.
- Air-dropping onto unseen enemy units now lands on a free square next to them and reveals them, instead of a refusal that gave their position away.
- Bases under a Punishment Sphere or nerve staple now show the drones being suppressed.
- Bases under a Punishment Sphere or nerve staple no longer show leftover superdrone faces.
- The PSYCH tab no longer credits a Punishment Sphere or nerve staple to Secret Projects.
- Fixed a crash at end of turn when a rioting base defected in a game without the Free Drones. The Free Drones' chance to win over a revolting base was inverted, about 25% instead of the documented 75%. It is now 75%.
- Fixed the Windows 11 24H2 freeze when starting a new game, saving or loading.
- Fixed a bug that could corrupt a running game when it was saved.
- Holding Shift or Ctrl no longer makes the game ignore your next map click.
- The technology breakthrough window now opens its description at the top.
- Closing a story interlude with a key no longer flashes the game menu or needs a second press.
- View Credits no longer plays a second copy of the menu music.
- The in-game music no longer keeps playing over the main menu after you leave a game.
- Large selected units now blink as a whole.
- The unit panel no longer shows a stale "moves remaining" count after a go-to order is given up for being unreachable.
- A loaded game no longer starts with the current unit half-selected, which ignored its first move.
- In view mode, holding the mouse on a unit no longer draws a move line that the release ignores.
- The unit panel now always shows the unit the game is waiting on.
- The map no longer breaks up when the camera jumps while fully zoomed out.
- Unit flags, base icons, terrain overlays, combat explosions and the Planet Buster cloud no longer vanish at the deepest zoom levels.
- Scroll bar thumbs now stay with the mouse while you drag them, even if the mouse leaves the scroll field.
- Scrolling lists no longer paint a stray row when you hover just below the last one.
- Clicking near a cell's edge in the production picker no longer picks its neighbour.
- In the Design Workshop's part pickers, clicking near a part's right edge no longer picks the next part, and the hover highlight clears when the mouse leaves.
- The unit picker now draws correctly with only one unit on the square.
- Scrolling a Datalinks article no longer shifts its line breaks or shows raw link markup.
- The bottom line of the notification ticker is no longer cut off by the console when the notification text is long.
- The drone-riots tutorial now points at the citizens row at every width.
- In the scenario editor, the HUD keeps responding after you paint terrain, and every palette tool shows when it is selected.
- Dialogs no longer draw with the wrong proportions after the scenario editor's EDIT DIPLOMACY window.
- The Datalinks entries for Cloaking Device, Deep Pressure Hull and Deep Radar now describe how hidden units are really detected, and the Waypoints entry explains the Modern Control Set's waypoints.
- In checkbox list popups, the right frame line no longer runs under the rows.

### PRACX fixes
- Fullscreen now keeps the mouse pointer on the game's monitor.
- The game now fills the screen correctly at any Windows display scaling, with no compatibility setting.
- Secret project movies once again end with the project's name and description.
- The minimap's viewport rectangle no longer vanishes or freezes while you scroll or zoom.
- Buttons near the screen edges now take clicks right away.
- The mouse wheel now scrolls lists instead of moving the selection.
- The mouse wheel over a list on top of the map now scrolls the list instead of zooming the map.
- The HQ report screens' technology and base lists no longer paint a stray row after a mouse-wheel scroll.

### Power-user settings
These go under `[UIMod]` in `Alpha Centauri.ini`.
- `SmoothPortraits=0` turns off the smooth portrait and picture enlarging.
- `FullscreenModeSwitch=1` brings back the real monitor resolution switch in Fullscreen.
- `DpiAware=0` leaves display scaling to Windows.
- `SmoothScroll=0` brings back PRACX's map scrolling.
- `BigF4Indicators=0` draws the F4 base-locator blink at its normal scaled size.
- `UpscaledVideos=0` plays the classic movies even with the HD Cinematics pack installed.
- `EscapeHotkey=` sets the key that frees the mouse pointer and minimises the game if it stops responding. The default is Ctrl+Alt+Shift+End.
- `MovieAudio=waveout` or `MovieAudio=off` changes how movie sound plays.
- `DirectPlayLanFix=0` turns off the home-network multiplayer fix.
