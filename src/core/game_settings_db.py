"""Game-specific settings advice, using each game's own menu names.

Each entry gives tips per bottleneck (``gpu``, ``cpu``, ``vram``, ``stutter``, ``headroom``) and optionally a
``note`` (something every player of that game should know) and ``fps_cap`` (a built-in frame-rate limit).
Only games whose settings menus are well known are listed; anything else gets Ghosty's general advice.
"""

from __future__ import annotations

import re

GAMES = [
    {
        "name": "Fortnite",
        "aliases": ["fortnite", "fortniteclient-win64-shipping.exe"],
        "gpu": ["In Settings → Video, set Shadows and Global Illumination to Off or Medium — they cost the most.",
                "Turn Reflections off, and switch off Nanite Virtualized Geometry and Hardware Ray Tracing.",
                "Under Anti-Aliasing & Super Resolution, choose DLSS (RTX cards) or TSR, set to Quality."],
        "cpu": ["Set Rendering Mode to “Performance – Lower Graphical Fidelity” (restart needed). It's built "
                "for exactly this and usually gives the biggest jump.",
                "Lower View Distance to Medium.",
                "Turn on NVIDIA Reflex Low Latency if you have an NVIDIA card."],
        "vram": ["Lower Textures to Medium, or use Performance rendering mode, which uses far less video memory.",
                 "Turn off Nanite Virtualized Geometry and Hardware Ray Tracing."],
        "stutter": ["Switch Rendering Mode to DirectX 12 and play a few matches — it builds a shader cache and "
                    "stutters less after that.",
                    "Set Frame Rate Limit a little below your average instead of Unlimited."],
        "headroom": ["Raise Textures and View Distance first — they improve the look the most."],
    },
    {
        "name": "VALORANT",
        "aliases": ["valorant", "valorant-win64-shipping.exe"],
        "note": "VALORANT is light on the graphics card; the processor usually sets the frame rate.",
        "gpu": ["In Settings → Video → Graphics Quality, set Anti-Aliasing to MSAA 2x or None.",
                "Turn off Bloom, Distortion and Cast Shadows."],
        "cpu": ["Set NVIDIA Reflex Low Latency to On + Boost (NVIDIA cards).",
                "Set Detail Quality and Material Quality to Low — they mainly cost processor time.",
                "Turn off Vignette, Bloom and Distortion."],
        "vram": ["Lower Texture Quality to Medium."],
        "stutter": ["Turn on “Limit FPS Always” and set it a little below your average frame rate."],
        "headroom": ["Raise Anisotropic Filtering to 8x or 16x and turn on Improve Clarity for sharper visuals."],
    },
    {
        "name": "Counter-Strike 2",
        "aliases": ["counter-strike 2", "cs2", "cs2.exe"],
        "gpu": ["In Video → Advanced Video, set Multisampling Anti-Aliasing Mode to 2x MSAA or CMAA2.",
                "Lower Global Shadow Quality and Shader Detail, and turn Ambient Occlusion off.",
                "Use FidelityFX Super Resolution at Quality if you need more."],
        "cpu": ["Set NVIDIA Reflex Low Latency to Enabled + Boost (NVIDIA cards).",
                "Lower Particle Detail and Dynamic Shadows (choose “Sun Only”)."],
        "vram": ["Lower Model / Texture Detail to Medium."],
        "stutter": ["Set a frame-rate cap with fps_max in the console (for example fps_max 200) a little below "
                    "your average."],
        "headroom": ["Raise Multisampling to 4x MSAA and Texture Filtering to Anisotropic 16x."],
    },
    {
        "name": "Apex Legends",
        "aliases": ["apex legends", "r5apex.exe", "r5apex_dx12.exe"],
        "gpu": ["In Settings → Video, lower Sun Shadow Coverage, Sun Shadow Detail and Spot Shadow Detail.",
                "Turn off Volumetric Lighting and Dynamic Spot Shadows.",
                "Lower Ambient Occlusion Quality, or set an Adaptive Resolution FPS Target."],
        "cpu": ["Lower Model Detail, Effects Detail and Ragdolls, and turn off Impact Marks.",
                "Turn on NVIDIA Reflex (NVIDIA cards)."],
        "vram": ["Lower Texture Streaming Budget one step — it's how much video memory textures may use.",
                 "Lower Texture Filtering to Anisotropic 4x."],
        "stutter": ["Lower Texture Streaming Budget if video memory is near full — over-budget textures cause "
                    "hitching.", "Cap the frame rate with +fps_max in Steam/EA launch options."],
        "headroom": ["Raise Texture Streaming Budget (if video memory allows) and Model Detail."],
    },
    {
        "name": "Call of Duty",
        "aliases": ["call of duty", "cod.exe", "warzone", "call of duty hq"],
        "gpu": ["In Graphics → Quality, turn on Upscaling (DLSS on RTX cards, otherwise FSR) at Quality.",
                "Lower Shadow Quality, Screen Space Reflections and Volumetric Quality.",
                "Lower Particle Resolution and turn off Bullet Impacts."],
        "cpu": ["Lower Particle Quality and turn off Bullet Impacts and Persistent Effects.",
                "Turn on NVIDIA Reflex Low Latency (NVIDIA cards)."],
        "vram": ["Lower Texture Resolution and set VRAM Scale Target to about 80%.",
                 "Turn off On-Demand Texture Streaming if you have a slow connection or disk."],
        "stutter": ["Let the shader pre-load finish in the main menu after every update before playing.",
                    "Set a Custom Frame Rate Limit a little below your average."],
        "headroom": ["Raise Texture Resolution if video memory allows."],
    },
    {
        "name": "Cyberpunk 2077",
        "aliases": ["cyberpunk 2077", "cyberpunk2077.exe"],
        "gpu": ["Turn Ray Tracing off (or use the Ray Tracing: Low preset) and enable DLSS or FSR at Quality.",
                "Set Screen Space Reflections Quality to Medium or Low — it's one of the most demanding "
                "settings.", "Lower Volumetric Fog Resolution, Volumetric Cloud Quality and Cascaded Shadows "
                "Resolution."],
        "cpu": ["In Settings → Gameplay, set Crowd Density to Medium or Low — the biggest processor saving.",
                "Turn on NVIDIA Reflex if available."],
        "vram": ["Lower Texture Quality to Medium (needs a restart) and turn off Ray Tracing."],
        "stutter": ["Install the game on an SSD — Night City streams a lot of data while you drive."],
        "headroom": ["Try Ray Tracing: Low with DLSS Quality, or raise Texture Quality if video memory allows."],
    },
    {
        "name": "Elden Ring",
        "aliases": ["elden ring", "eldenring.exe", "elden ring nightreign", "nightreign.exe"],
        "note": "The game is locked to 60 FPS, so 60 is the best you'll see.",
        "fps_cap": 60,
        "gpu": ["Set Ray Tracing Quality to Off.",
                "Lower Shadow Quality, Volumetric Quality and Global Illumination Quality to Medium.",
                "Lower Grass Quality — fields of grass are demanding."],
        "cpu": ["Lower Grass Quality and Effects Quality."],
        "vram": ["Lower Texture Quality to Medium."],
        "stutter": ["Elden Ring stutters while it compiles shaders in new areas; it gets smoother the longer you "
                    "play the same save."],
        "headroom": ["You're at the 60 FPS cap — raise Shadow and Lighting Quality, or try Ray Tracing Low."],
    },
    {
        "name": "Grand Theft Auto V",
        "aliases": ["grand theft auto v", "gta v", "gta5.exe", "gta5_enhanced.exe", "grand theft auto v enhanced"],
        "gpu": ["Set Grass Quality to High instead of Ultra/Very High — it costs a lot for little gain.",
                "Turn MSAA off and use FXAA, and lower Shadow Quality and Reflection MSAA."],
        "cpu": ["Lower Population Density, Population Variety and Distance Scaling.",
                "In Advanced Graphics, turn Extended Distance Scaling down or off."],
        "vram": ["Turn MSAA off and lower Texture Quality to High — the video-memory meter in the menu shows "
                 "the effect."],
        "stutter": ["Lower Extended Distance Scaling and Population Density."],
        "headroom": ["Raise Texture Quality and Shader Quality before anything else."],
    },
    {
        "name": "Red Dead Redemption 2",
        "aliases": ["red dead redemption 2", "rdr2.exe"],
        "gpu": ["Lower Volumetric Lighting Quality, Volumetrics Raymarch Resolution and Particle Lighting Quality.",
                "Set Soft Shadows and Grass Shadows to Medium, and keep MSAA off (use TAA or DLSS/FSR).",
                "Set Water Physics Quality to its lowest steps."],
        "cpu": ["Lower Tree Quality and Grass Level of Detail.", "Use the Vulkan API rather than DirectX 12."],
        "vram": ["Lower Texture Quality to High and keep MSAA and Reflection MSAA off."],
        "stutter": ["Switch the Graphics API to Vulkan — it usually stutters less in this game."],
        "headroom": ["Raise Texture Quality to Ultra if video memory allows — it barely affects frame rate."],
    },
    {
        "name": "Baldur's Gate 3",
        "aliases": ["baldur's gate 3", "baldurs gate 3", "bg3.exe", "bg3_dx11.exe"],
        "note": "Act 3 (the city of Baldur's Gate) is processor-heavy on every PC; lower frame rates there are "
                "normal.",
        "gpu": ["Turn on DLSS or FSR at Quality, and lower Shadow Quality and Fog Quality."],
        "cpu": ["Lower Animation Level of Detail and Instance Distance.",
                "Use DirectX 11 if you have a lot of processor stutter in Act 3."],
        "vram": ["Lower Texture Quality to Medium."],
        "stutter": ["Turn on Slow HDD Mode if the game is on a hard drive."],
        "headroom": ["Raise Model Quality and Texture Quality first."],
    },
    {
        "name": "Rocket League",
        "aliases": ["rocket league", "rocketleague.exe"],
        "gpu": ["Set Render Quality to High Performance and Render Detail to Performance.",
                "Turn off Ambient Occlusion, Depth of Field, Bloom, Light Shafts and Dynamic Shadows."],
        "cpu": ["Lower World Detail and Particle Detail to Performance, and turn off Weather Effects."],
        "vram": ["Lower Texture Detail to Performance."],
        "stutter": ["Set a Frame Rate cap (Settings → Video) a little below your average instead of Uncapped."],
        "headroom": ["Turn on High Quality Shaders and raise Texture Detail."],
    },
    {
        "name": "League of Legends",
        "aliases": ["league of legends", "league of legends.exe"],
        "note": "League is light; frame drops are usually other programs or overheating rather than settings.",
        "gpu": ["Lower Shadow Quality and Effects Quality, and turn off Anti-Aliasing."],
        "cpu": ["Lower Environment Quality and Effects Quality, and close browsers while playing."],
        "vram": ["Lower Character Quality."],
        "stutter": ["Set Frame Rate Cap to a value just below your average, and turn off Wait for Vertical Sync."],
        "headroom": ["Raise Character and Environment Quality to Very High."],
    },
    {
        "name": "Overwatch 2",
        "aliases": ["overwatch 2", "overwatch", "overwatch.exe"],
        "gpu": ["Lower Shadow Detail, Local Reflections and Ambient Occlusion.",
                "Set Render Scale to 90% or turn on FSR/DLSS."],
        "cpu": ["Lower Effects Detail and Model Detail, and turn on NVIDIA Reflex (NVIDIA cards).",
                "Turn on Reduce Buffering."],
        "vram": ["Lower Texture Quality to Medium."],
        "stutter": ["Set Frame Rate to Custom with a limit a little below your average."],
        "headroom": ["Raise Texture Quality and Model Detail; keep Render Scale at 100%."],
    },
    {
        "name": "Destiny 2",
        "aliases": ["destiny 2", "destiny2.exe"],
        "gpu": ["Lower Shadow Quality, Screen Space Ambient Occlusion and Depth of Field.",
                "Lower Render Resolution to about 90% or turn off Light Shafts."],
        "cpu": ["Lower Environmental Detail Distance, Character Detail Distance and Foliage Detail Distance."],
        "vram": ["Lower Texture Quality to Medium."],
        "stutter": ["Turn on a Framerate Cap a little below your average."],
        "headroom": ["Raise Foliage Detail Distance and Texture Quality."],
    },
    {
        "name": "PUBG: Battlegrounds",
        "aliases": ["pubg", "pubg: battlegrounds", "tslgame.exe"],
        "gpu": ["Lower Shadows and Post-Processing to Very Low or Low, and Effects to Low.",
                "Keep Screen Scale at 100 and Anti-Aliasing at Medium."],
        "cpu": ["Lower View Distance and Foliage to Medium or Low."],
        "vram": ["Lower Texture to Medium."],
        "stutter": ["Cap the frame rate in Graphics settings a little below your average."],
        "headroom": ["Raise Texture and Anti-Aliasing first."],
    },
    {
        "name": "Starfield",
        "aliases": ["starfield", "starfield.exe"],
        "gpu": ["Turn on DLSS, FSR 3 or XeSS at Quality and lower Render Resolution Scale to 75%.",
                "Lower Shadow Quality, Volumetric Lighting and Indirect Lighting.", "Lower Grass Quality."],
        "cpu": ["Set Crowd Density to Low — cities like New Atlantis are processor-heavy."],
        "vram": ["Lower Texture Quality and Shadow Quality."],
        "stutter": ["Install the game on an SSD — Starfield requires one for smooth loading."],
        "headroom": ["Raise Render Resolution Scale towards 100%."],
    },
    {
        "name": "Minecraft",
        "aliases": ["minecraft", "minecraft for windows", "minecraft.windows.exe", "minecraft (bedrock)"],
        "gpu": ["In Video Settings, lower Render Distance and turn off Fancy Graphics and Beautiful Skies.",
                "Turn Ray Tracing off if it's on."],
        "cpu": ["Lower Render Distance (and Simulation Distance in worlds you host) — the biggest processor "
                "saving."],
        "vram": ["Use a lower-resolution resource pack, and turn off Ray Tracing."],
        "stutter": ["Lower Render Distance; big redstone builds and many mobs also cause stutter."],
        "headroom": ["Raise Render Distance a few chunks."],
    },
    {
        "name": "Minecraft (Java)",
        "aliases": ["minecraft java", "minecraft (java)", "minecraft launcher"],
        "gpu": ["In Video Settings, set Graphics to Fast, turn Clouds off and lower Render Distance."],
        "cpu": ["Lower Render Distance and Simulation Distance.",
                "The free Sodium mod (via Fabric) often doubles the frame rate on Java Edition."],
        "vram": ["Use a lower-resolution resource pack or shader preset."],
        "stutter": ["Give Minecraft more memory in the launcher's JVM arguments only if it uses all of it "
                    "(4–6 GB is plenty for most players)."],
        "headroom": ["Raise Render Distance, or set Graphics to Fancy."],
    },
    {
        "name": "No Man's Sky",
        "aliases": ["no man's sky", "no mans sky", "nms.exe"],
        "gpu": ["Lower Volumetric Quality, Shadow Quality and Terrain Tessellation.",
                "Turn on DLSS or FSR at Quality."],
        "cpu": ["Lower Planet Quality and Base Complexity — big bases and busy planets cost processor time."],
        "vram": ["Lower Texture Quality."],
        "stutter": ["Lower Planet Quality; stutter when flying low over planets is usually terrain generation."],
        "headroom": ["Raise Texture Quality and Planet Quality."],
    },
    {
        "name": "Valheim",
        "aliases": ["valheim", "valheim.exe"],
        "gpu": ["Lower Shadow quality and turn off Distant shadows and Tessellation.",
                "Lower Vegetation quality."],
        "cpu": ["Lower Point lights and Point light shadows — big bases with lots of fires and torches are the "
                "usual cause of low frame rates."],
        "vram": ["Lower Vegetation quality and Shadow quality."],
        "stutter": ["Big bases slow the game for everyone nearby; lowering Point lights helps most."],
        "headroom": ["Raise Vegetation quality and Shadow quality."],
    },
    {
        "name": "Roblox",
        "aliases": ["roblox", "robloxplayerbeta.exe"],
        "gpu": ["Press Esc → Settings, set Graphics Mode to Manual and lower Graphics Quality a few notches."],
        "cpu": ["Lower Graphics Quality in the Esc → Settings menu — busy games are processor-heavy at high "
                "quality."],
        "vram": ["Lower Graphics Quality in the Esc → Settings menu."],
        "stutter": ["Lower Graphics Quality; lag in busy servers is often the game's server, not your PC."],
        "headroom": ["Set Graphics Mode to Manual and raise Graphics Quality."],
    },
    {
        "name": "Marvel Rivals",
        "aliases": ["marvel rivals", "marvel-win64-shipping.exe"],
        "gpu": ["Set Global Illumination and Reflection Quality to Low — they're the most demanding.",
                "Choose a Super Resolution Type (DLSS on RTX cards, otherwise FSR or XeSS) at Quality.",
                "Lower Shadow Quality and Effects Quality."],
        "cpu": ["Turn on NVIDIA Reflex (NVIDIA cards) and lower Effects Quality."],
        "vram": ["Lower Texture Quality and Global Illumination."],
        "stutter": ["Let shaders finish compiling at first launch after an update; it smooths out after a few "
                    "matches."],
        "headroom": ["Raise Shadow Quality and Texture Quality."],
    },
]

_INDEX: dict[str, dict] = {}


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"[™®©]", "", (text or "").lower())).strip()


for _game in GAMES:
    for _alias in [_game["name"], *_game["aliases"]]:
        _INDEX.setdefault(_key(_alias), _game)


def lookup(name: str = "", exe: str = "") -> dict | None:
    """The settings profile for a game, matched by name or executable."""
    for candidate in (exe, name):
        profile = _INDEX.get(_key(candidate))
        if profile:
            return profile
    key = _key(name)
    if key:
        for alias, profile in _INDEX.items():
            # "Call of Duty: Black Ops 6" → Call of Duty; avoid tiny aliases matching everything.
            if len(alias) >= 6 and (key.startswith(alias + " ") or key == alias):
                return profile
    return None
