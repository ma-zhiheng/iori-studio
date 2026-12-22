"""Build the Iori mechanical recital in an isolated Blender process.

Blender owns the geometry, lighting, animation curves, and optional film render.
No geometry downloads, external rig, drivers, or embedded executable scripts.
"""

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fingering import DARK, HINGE, KEY, THROW, Hand, X, depression, restrikes


def material(name, rgb, rough=0.38, metal=0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1)
    if not mat.node_tree:
        mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*rgb, 1)
    shader.inputs["Metallic"].default_value = metal
    shader.inputs["Roughness"].default_value = rough
    return mat


def obj(name, data):
    ob = bpy.data.objects.new(name, data)
    group.objects.link(ob)
    return ob


def mesh(name, vertices, faces, mat, bevel=0):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    data.materials.append(mat)
    ob = obj(name, data)
    if bevel:
        mod = ob.modifiers.new("Soft edges", "BEVEL")
        mod.width = bevel
        mod.segments = 3
        mod.harden_normals = True
    return ob


def box(name, pos, dims, mat, bevel=0.08, origin=None):
    base = Vector(pos)
    pivot = Vector(origin) if origin else base
    x, y, z = (e / 2 for e in dims)
    vertices = [
        base - pivot + Vector((u, v, w))
        for w in (-z, z)
        for u, v in [(-x, -y), (x, -y), (x, y), (-x, y)]
    ]
    faces = [(3, 2, 1, 0), (4, 5, 6, 7)] + [
        (i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)
    ]
    ob = mesh(name, vertices, faces, mat, bevel)
    ob.location = pivot
    return ob


def profile(name, rings, mat, count=20):
    """A surface of elliptical cross-sections, built along local Y."""
    verts, faces = [], []
    for j, (y, w, h, x, z) in enumerate(rings):
        n = len(verts)
        for i in range(count):
            a = 2 * math.pi * i / count
            verts.append((x + w * math.cos(a), y, z + h * math.sin(a)))
            if j:
                v, u = n + i, n + (i + 1) % count
                faces.append((v - count, v, u, u - count))
    faces.append(tuple(range(count)))
    faces.append(tuple(range(len(verts) - 1, len(verts) - count - 1, -1)))
    part = mesh(name, verts, faces, mat)
    for poly in part.data.polygons:
        poly.use_smooth = True
    return part


def tube(name, start, stop, radius, mat):
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions = "3D"
    data.bevel_depth = radius
    data.bevel_resolution = 2
    spline = data.splines.new("POLY")
    spline.points.add(1)
    for p, co in zip(spline.points, (start, stop)):
        p.co = (*co, 1)
    data.materials.append(mat)
    return obj(name, data)


def curve(ob, path, index, points):
    """Bulk-write action channels. Avoid an RNA update on every frame."""
    ad = ob.animation_data_create()
    if not ad.action:
        ad.action = bpy.data.actions.new(ob.name)
    action = ad.action
    if hasattr(action, "fcurve_ensure_for_datablock"):
        fc = action.fcurve_ensure_for_datablock(ob, path, index=index)
    else:
        fc = action.fcurves.new(data_path=path, index=index)
    keys = fc.keyframe_points
    keys.add(len(points))
    keys.foreach_set("co", [v for pair in points for v in pair])
    linear = (
        bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    )
    keys.foreach_set("interpolation", [linear] * len(points))
    fc.update()


def instrument(events):
    """Pivoting keys, damper felt, lacquered rails, open iron plate and strings."""
    ivory = material("Key porcelain", (0.90, 0.852, 0.736), 0.28)
    black = material("Ebony", (0.009, 0.012, 0.017), 0.205)
    felt = material("Wine felt", (0.34, 0.012, 0.018), 0.91)
    plate = material("Bronze frame", (0.235, 0.107, 0.044), 0.34, 0.72)
    steel = material("Tuning steel", (0.4, 0.42, 0.42), 0.24, 0.94)
    copper = material("Copper wound strings", (0.52, 0.195, 0.055), 0.35, 0.85)
    box("Soundboard", (0, 50, -0.7), (130, 62, 1), plate)
    box("Keybed", (0, 7.2, -2.9), (132, 21, 2.4), lacquer, 0.24)
    box("Front lip", (0, -1.67, -1.9), (129, 2.85, 1.5), lacquer, 0.25)
    box("Front inlay", (0, -2.5, -1.14), (129, 0.075, 0.09), brass, 0.02)
    box("Damper felt", (0, 15.36, 0.44), (125, 0.65, 1.05), felt, 0.05)
    box("Nameboard", (0, 19.65, 3.38), (130, 8.3, 7.4), lacquer, 0.28)
    box("Lower ribbon", (0, 15.47, 2.05), (129, 0.13, 0.12), brass, 0.035)
    box("Fallboard hinge", (0, 23.2, 7.1), (128, 0.26, 0.22), brass, 0.065)
    box("Harp rail", (0, 28.1, 1.5), (129, 6, 3.6), plate, 0.28)
    box("Open well", (0, 54, -0.4), (128, 46, 0.72), ebony)
    for i in (-1, 1):
        box("Cheek block", (64.1 * i, 7.65, 1.5), (5.5, 16.25, 6.7), lacquer, 0.42)
        box("Case rim", (66.5 * i, 34, 3), (2.4, 78, 9.5), lacquer, 0.54)
        box("Case inlay", (66.5 * i, 34, 7.73), (0.14, 75, 0.06), brass, 0.018)
        for r in range(3):
            box(
                "Lid hinge",
                (i * (32 + r * 2), 22.25, 7.15),
                (1.8, 1.76, 0.22),
                brass,
                0.08,
            )
    letters = bpy.data.curves.new("Piano maker", "FONT")
    letters.body = "I  O  R  I"
    letters.align_x = "CENTER"
    letters.align_y = "CENTER"
    letters.size = 2.7
    letters.extrude = 0.025
    letters.bevel_depth = 0.011
    letters.materials.append(brass)
    obj("Signature", letters).location = (0, 19.55, 7.11)
    for i in range(25):
        box("Oak floor", (8.46 * (i - 12), 0, -23), (8.4, 190, 1), timber, 0.06)

    strikes = defaultdict(list)
    signal = {}
    for hand, rgb in zip(
        ("R", "L", "R2", "L2"),
        ((0.06, 0.89, 0.64), (1, 0.47, 0.15), (0.32, 0.56, 1.0), (0.97, 0.29, 0.43)),
    ):
        mat = material(hand + " indicator", rgb)
        shader = mat.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Emission Color"].default_value = (*rgb, 1)
        shader.inputs["Emission Strength"].default_value = 1.4
        signal[hand] = mat
    for on, off, p, v, h in events:
        strikes[p].append((on, off, h))
    for p, x in X.items():
        dark = p % 12 in DARK
        # Recess the white key's rear stem to clear adjacent accidentals.
        if dark:
            key = box(
                f"Black {p}",
                (x, 10.61, 0.48),
                (1.31, 9.39, 1.56),
                black,
                0.113,
                (x, HINGE, 0),
            )
        else:
            dist_l = x - X[p - 1] - 0.743 if p > 21 and (p - 1) % 12 in DARK else 1.129
            dist_r = X[p + 1] - x - 0.743 if p < 108 and (p + 1) % 12 in DARK else 1.129
            key = box(
                f"White {p}",
                (x, 2.92, -0.77),
                (KEY - 0.085, 5.87, 1.54),
                ivory,
                0.062,
                (x, HINGE, 0),
            )
            stem = box(
                f"Stem {p}",
                ((dist_r - dist_l) / 2, 10.62 - HINGE, -0.77),
                (dist_l + dist_r, 9.57, 1.54),
                ivory,
                0.026,
            )
            stem.parent = key
        if strikes[p]:
            motion = depression(strikes[p])
            curve(
                key,
                "rotation_euler",
                0,
                [(1 + t * fps, THROW * depth) for t, depth in motion],
            )
            for hand in sorted({note[-1] for note in strikes[p]}):
                light = box(
                    f"{hand} key {p}",
                    (x, 16.6, 7.15),
                    (1.01, 0.26, 0.06),
                    signal[hand],
                    0.02,
                )
                brightness = depression([n for n in strikes[p] if n[-1] == hand])
                curve(
                    light,
                    "location",
                    2,
                    [(1 + t * fps, 6.90 + 0.25 * k) for t, k in brightness],
                )
        count = 1 if p < 35 else 2 if p < 50 else 3
        for i in range(count):
            pos = x + 0.265 * (i - (count - 1) / 2)
            y = 27.2 + 0.9 * i + 0.32 * (p % 2)
            tube(
                "String",
                (pos, y, 3.66),
                (pos * 0.83 + 6, 72, 2.8),
                0.071 if count == 1 else 0.048,
                copper if p < 50 else steel,
            )
            tube("Pin", (pos, y, 3.25), (pos, y, 3.94), 0.224, steel)
    for x in (-61, -37, -4, 31, 61):
        tube("Harp strut", (x, 29.8, 4.3), (0.84 * x + 4, 73, 4.4), 1.26, brass)


def camera_and_lights():
    def aim(o, pos, target):
        o.location = pos
        o.rotation_euler = (
            (Vector(target) - Vector(pos)).to_track_quat("-Z", "Y").to_euler()
        )

    camera = obj("Concert camera", bpy.data.cameras.new("Concert camera"))
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 146
    camera.data.clip_end = 650
    aim(camera, (0, -72, 164), (0, 6, 0))
    scene.camera = camera
    scene.world = bpy.data.worlds.new("Evening")
    scene.world.color = (0.095, 0.131, 0.156)
    for name, color, energy, size, pos in (
        ("Softbox", (1, 0.89, 0.73), 171000, 83, (-62, -49, 96)),
        ("Rim", (0.68, 0.86, 1.0), 133000, 64, (73, 30, 86)),
        ("Gold line", (1, 0.57, 0.27), 42000, 50, (-15, 68, 39)),
    ):
        lamp = bpy.data.lights.new(name, type="AREA")
        lamp.energy, lamp.color, lamp.size = energy, color, size
        lamp.shape = "DISK"
        aim(obj(name, lamp), pos, (0, 6, 0))
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_perspective = "CAMERA"
                area.spaces.active.overlay.show_overlays = False
                area.spaces.active.shading.color_type = "MATERIAL"


def link(name, radius, mat, thumb=False):
    """Rounded phalanx or a forearm with a narrow wrist cuff."""
    rings = [
        (0.00, 0.12),
        (0.04, 0.73),
        (0.17, 0.98),
        (0.46, 1),
        (0.79, 0.93),
        (0.92, 0.77),
        (0.98, 0.46),
        (1, 0.06),
    ]
    if thumb:
        rings = [(y, r * 1.06) for y, r in rings]
    return profile(name, [(y, radius * r, radius * r, 0, 0) for y, r in rings], mat, 14)


def hardware(name, sign, cloth):
    parts = {}
    parts["arm"] = profile(
        name + " sleeve",
        [
            (0, 5.4, 5.1, 0, 0),
            (0.26, 5.3, 5, 0, 0),
            (0.74, 4.2, 3.9, 0, 0),
            (0.86, 3.9, 3.6, 0, 0),
            (0.885, 4.01, 3.7, 0, 0),
            (0.92, 3.94, 3.6, 0, 0),
            (1, 3.16, 3, 0, 0),
        ],
        cloth,
        24,
    )
    parts["cuff"] = profile(
        name + " brass cuff",
        [
            (0.915, 3.96, 3.68, 0, 0),
            (0.922, 3.96, 3.68, 0, 0),
            (0.931, 3.88, 3.6, 0, 0),
        ],
        brass,
        24,
    )
    parts["palm"] = profile(
        name + " palm",
        [
            (-1.8, 2.0, 1.7, 0, 0),
            (-0.7, 2.82, 1.97, 0, 0),
            (0.6, 2.85, 1.98, 0, 0),
            (2.6, 3.5, 2.21, -0.39 * sign, 0.17),
            (4.1, 3.93, 2.29, -0.47 * sign, 0.29),
            (5.3, 4.17, 2.12, -0.33 * sign, 0.47),
            (6.25, 4.13, 1.84, -0.11 * sign, 0.53),
            (7.24, 3.89, 1.53, 0.05 * sign, 0.39),
            (7.74, 3.48, 1.19, 0.06 * sign, 0.31),
            (8.15, 2.85, 0.72, 0, 0.1),
            (8.32, 1.62, 0.51, 0, 0.09),
        ],
        shell,
        28,
    )
    for i, radius in enumerate((0.98, 0.85, 0.86, 0.80, 0.72)):
        for bone in range(3):
            parts[i, bone] = link(
                f"{name} finger {i + 1}.{bone + 1}",
                radius * (1 - 0.088 * bone),
                shell,
                i == 0,
            )
            parts[i, bone, "joint"] = link(
                f"{name} pivot {i + 1}.{bone + 1}", radius * (0.95 - 0.07 * bone), brass
            )
    return parts


def simplify(frames, values, epsilon):
    """Fit bounded-error linear segments in one pass, keeping exact endpoints."""
    result = [(frames[0], values[0])]
    low, high = -math.inf, math.inf
    for i in range(1, len(values)):
        x, y = result[-1]
        dx = frames[i] - x
        slope = (values[i] - y) / dx
        if not low <= slope <= high:
            x, y = frames[i - 1], values[i - 1]
            result.append((x, y))
            dx = frames[i] - x
            slope = (values[i] - y) / dx
            low, high = -math.inf, math.inf
        low = max(low, slope - epsilon / dx)
        high = min(high, slope + epsilon / dx)
    result.append((frames[-1], values[-1]))
    return result


def performer(name, notes, anchor, cloth):
    hand = Hand(notes, name.startswith("R"))
    sign = hand.sign
    parts = hardware(name, sign, cloth)
    # Evaluate only moving frames. This caps pose count even for dense tremoli.
    moments = {0, scene.frame_end - 1}
    for on, off, *_ in notes:
        moments.update(
            range(math.floor((on - 0.39) * fps), math.ceil((on + 0.18) * fps) + 1)
        )
        moments.update(range(math.floor(off * fps), math.ceil((off + 0.13) * fps) + 1))
    times = [f / fps for f in sorted(moments) if 0 <= f < scene.frame_end]
    channels = defaultdict(list)
    previous = {}

    def keyframe(k, start, end=None):
        ob = parts[k]
        values = list(start)
        if end is not None:
            vec = end - start
            q = vec.to_track_quat("Y", "Z")
            if k in previous and q.dot(previous[k]) < 0:
                q.negate()
            previous[k] = q
            ob.rotation_mode = "QUATERNION"
            values.extend(q)
            values.append(max(0.01, vec.length))
        channels[k].append(values)

    for t in times:
        wrist = Vector(hand.center(t))
        elbow = Vector((0.29 * wrist.x + 0.71 * anchor, -48, -5))
        keyframe("arm", elbow, wrist)
        keyframe("cuff", elbow, wrist)
        keyframe("palm", wrist)
        for i, offset in enumerate(
            (
                (-3.03, 3.45, -0.7),
                (-2.46, 7.55, 0.35),
                (-0.52, 7.94, 0.44),
                (1.41, 7.69, 0.19),
                (3.23, 6.99, -0.16),
            )
        ):
            root = wrist + Vector((sign * offset[0], offset[1], offset[2]))
            tip = Vector(hand.fingertip(i, t, wrist))
            # Planar knuckle arc. The middle joint rises when the hand closes.
            reach = (tip - root).length
            length0 = (9.5, 9.2, 9.7, 9.2, 7.9)[i]
            flex = max(0.55, 0.46 * math.sqrt(max(0, length0**2 - reach**2)))
            if i == 0:
                flex *= 0.53
            a = root.lerp(tip, 0.43) + Vector((0, 0.73 * flex, 0.79 * flex))
            b = root.lerp(tip, 0.76) + Vector((0, 0.58 * flex, 0.58 * flex))
            for j, (u, v) in enumerate(((root, a), (a, b), (b, tip))):
                keyframe((i, j), u.lerp(v, -0.065), u.lerp(v, 1.12))
                keyframe(
                    (i, j, "joint"), u - Vector((0, 0.75, 0)), u + Vector((0, 0.75, 0))
                )

    frames = [1 + t * fps for t in times]
    for k, values in channels.items():
        ob = parts[k]
        for axis, lane in enumerate(zip(*values)):
            path, index = (
                ("location", axis)
                if axis < 3
                else ("rotation_quaternion", axis - 3)
                if axis < 7
                else ("scale", 1)
            )
            if max(lane) - min(lane) < 1e-6:
                getattr(ob, path)[index] = lane[0]
            else:
                curve(
                    ob,
                    path,
                    index,
                    simplify(frames, lane, 0.00055 if "quaternion" in path else 0.004),
                )


def collection(name):
    c = bpy.data.collections.new(name)
    scene.collection.children.link(c)
    return c


def main():
    global scene, group, fps, length, brass, lacquer, ebony, timber, shell
    root = Path(sys.argv[sys.argv.index("--") + 1])
    config = json.loads((root / "scene.json").read_text(encoding="utf8"))
    events, length, fps = restrikes(config["events"]), config["length"], config["fps"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not config["save"]:
        # Resolve //recital.mp4 relative to this file. Blender interprets # and
        # {} as path templates even when they occur in the OS temp prefix.
        bpy.ops.wm.save_as_mainfile(filepath=str(root / "anchor.blend"))
    scene = bpy.context.scene
    scene.unit_settings.scale_length = 0.01
    scene.frame_start, scene.frame_end = 1, math.ceil(length * fps)
    scene.render.fps = fps
    scene.render.resolution_percentage = 100
    scene.render.resolution_y = config["height"]
    scene.render.resolution_x = config["height"] * 16 // 9
    scene.render.engine = config["engine"]
    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = config["samples"]
    if scene.render.engine == "CYCLES":
        scene.cycles.samples = config["samples"]
        scene.cycles.use_denoising = True
        scene.cycles.max_bounces = 4
    scene.view_settings.view_transform = "AgX"
    brass = material("Champagne brass", (0.85, 0.475, 0.14), 0.255, 0.81)
    ebony = material("Hammer well", (0.025, 0.013, 0.009), 0.78)
    lacquer = material("Midnight lacquer", (0.012, 0.021, 0.026), 0.18, 0.39)
    timber = material("Smoked walnut", (0.072, 0.042, 0.029), 0.76)
    shell = material("Ivory enamel", (0.785, 0.64, 0.451), 0.31, 0.14)
    charcoal = material("Charcoal sleeves", (0.028, 0.052, 0.061), 0.66)
    wine = material("Burgundy sleeves", (0.14, 0.036, 0.034), 0.68)

    group = collection("01 Piano")
    instrument(events)
    group = collection("02 Stage")
    camera_and_lights()
    hands = defaultdict(list)
    for on, off, p, v, h in events:
        hands[h].append((on, off, p, v))
    duet = any(len(k) > 1 for k in hands)
    for h, notes in hands.items():
        group = collection("Performer " + h)
        anchor = (
            {"R": 42, "L": 15, "R2": -16, "L2": -44}[h]
            if duet
            else (18 if h == "R" else -18)
        )
        performer(h, notes, anchor, wine if h.endswith("2") else charcoal)
    scene.frame_set(1)
    seq = scene.sequence_editor_create()
    strips = seq.strips if hasattr(seq, "strips") else seq.sequences
    clip = strips.new_sound(
        "Performance", str(root / "performance.wav"), channel=1, frame_start=1
    )
    clip.sound.pack()
    clip.sound.filepath = "//performance.wav"
    scene.render.image_settings.media_type = "VIDEO"
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    scene.render.ffmpeg.audio_codec = "AAC"
    scene.render.ffmpeg.audio_bitrate = 192
    scene.render.filepath = "//recital.mp4"
    if config["save"]:
        bpy.ops.wm.save_as_mainfile(filepath=str(root / "recital.blend"), compress=True)
    else:
        # Mux the WAV separately to make the audio independent of system devices.
        scene.render.ffmpeg.audio_codec = "NONE"
        scene.render.use_sequencer = False
        bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    main()
