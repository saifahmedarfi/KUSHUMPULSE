// GObject type names must be unique in the running shell. A live reload of the
// extension evaluates the classes again, so every load gets its own suffix.
const LOAD = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e6).toString(36)}`;

export function typeName(base) {
    return `${base}_${LOAD}`;
}
