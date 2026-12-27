// Fresh file paths for sprites.
//
// St.TextureCache keys images by file URI and keeps them for the life of the
// shell, so after an update (or a live reload) an overwritten base.png would
// still be drawn from the old pixels. Each sprite folder is therefore copied
// once into ~/.cache/kushum/sprite-cache/<folder>-<fingerprint>/ and loaded
// from there: a new build gets new paths, an unchanged one reuses its copy.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

const CACHE = GLib.build_filenamev([GLib.get_user_cache_dir(), 'kushum', 'sprite-cache']);
const KEEP = /\.(png|json)$/;

function sum(s) {
    return GLib.compute_checksum_for_string(GLib.ChecksumType.SHA1, s, -1).slice(0, 12);
}

function listing(dir) {
    const out = [];
    const en = Gio.File.new_for_path(dir).enumerate_children('standard::name,standard::size,time::modified',
        Gio.FileQueryInfoFlags.NONE, null);
    let info;
    while ((info = en.next_file(null))) {
        const n = info.get_name();
        if (KEEP.test(n))
            out.push([n, info.get_size(), info.get_attribute_uint64('time::modified')]);
    }
    en.close(null);
    return out.sort((a, b) => (a[0] < b[0] ? -1 : 1));
}

function prune(prefix, keep) {
    try {
        const en = Gio.File.new_for_path(CACHE).enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
        let info;
        while ((info = en.next_file(null))) {
            const n = info.get_name();
            if (n.startsWith(`${prefix}-`) && n !== keep) {
                const d = Gio.File.new_for_path(`${CACHE}/${n}`);
                const files = d.enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
                let f;
                while ((f = files.next_file(null)))
                    d.get_child(f.get_name()).delete(null);
                files.close(null);
                d.delete(null);
            }
        }
        en.close(null);
    } catch (e) {
        // stale copies are harmless
    }
}

const done = new Map();     // source dir -> fresh dir, for this load of the extension

export function freshDir(dir) {
    if (!dir || !GLib.file_test(dir, GLib.FileTest.IS_DIR))
        return dir;
    try {
        const files = listing(dir);
        const prefix = sum(dir);
        const name = `${prefix}-${sum(JSON.stringify(files))}`;
        const target = `${CACHE}/${name}`;
        if (done.get(dir) === target)
            return target;
        if (!GLib.file_test(`${target}/.complete`, GLib.FileTest.EXISTS)) {
            GLib.mkdir_with_parents(target, 0o700);
            for (const [n] of files) {
                Gio.File.new_for_path(`${dir}/${n}`).copy(Gio.File.new_for_path(`${target}/${n}`),
                    Gio.FileCopyFlags.OVERWRITE, null, null);
            }
            GLib.file_set_contents(`${target}/.complete`, dir);
        }
        prune(prefix, name);
        done.set(dir, target);
        return target;
    } catch (e) {
        console.warn(`[kushum] sprite cache unavailable, loading ${dir} directly: ${e.message}`);
        return dir;
    }
}

// a fresh path for one sprite file (falls back to the original path)
export function freshPath(path) {
    const dir = GLib.path_get_dirname(path);
    const fresh = freshDir(dir);
    const p = `${fresh}/${GLib.path_get_basename(path)}`;
    return GLib.file_test(p, GLib.FileTest.EXISTS) ? p : path;
}
