// JavaScript for Automation. All request data arrives as one JSON argument.
const names = {id: "id", name: "name"};
const photo = {id: "id", filename: "filename", date: "date", favorite: "favorite"};
const song = {title: "name", artist: "artist", album: "album"};

function describe(item, fields) {
    const result = {};
    for (const key of Object.keys(fields)) result[key] = item[fields[key]]();
    return result;
}

function page(collection, limit, fields) {
    if (collection == null) return {items: [], truncated: false};
    const count = collection.length;
    const items = [];
    // Search returns an array of references. Only batch a bounded app collection.
    if (!Array.isArray(collection) && count > 1 && count <= limit) {
        const keys = Object.keys(fields);
        const columns = keys.map(key => collection[fields[key]]());
        if (columns.every(column => column && column.length === count)) {
            for (let i = 0; i < count; ++i) {
                const row = {};
                keys.forEach((key, j) => { row[key] = columns[j][i]; });
                items.push(row);
            }
            return {items, truncated: false};
        }
    }
    for (let i = 0; i < Math.min(count, limit); ++i) {
        items.push(describe(collection[i], fields));
    }
    return {items, truncated: count > limit};
}

function photos(request) {
    const app = Application("com.apple.Photos");
    if (request.action === "albums") {
        return page(app.albums, request.limit, names);
    }
    const matches = request.action === "album"
        ? app.albums.byId(request.query).mediaItems
        : app.search({for: request.query});
    return page(matches, request.limit, photo);
}

function music(request) {
    const app = Application("com.apple.Music");
    switch (request.action) {
        case "status": {
            if (!app.running()) return {state: "stopped", track: null};
            const state = app.playerState();
            return {state, track: state === "stopped" ? null : describe(app.currentTrack, song)};
        }
        case "playlists":
            return page(app.playlists, request.limit, names);
        case "playlist":
            return page(app.playlists.byId(Number(request.query)).tracks, request.limit, song);
        case "search": {
            const library = app.sources.whose({kind: "library"})[0].libraryPlaylists[0];
            return page(app.search(library, {for: request.query}), request.limit, song);
        }
        case "play": app.play(); break;
        case "pause":
            if (!app.running()) return {requested: "pause", already_stopped: true};
            app.pause();
            break;
        case "next": app.nextTrack(); break;
        case "previous": app.previousTrack(); break;
        default: throw Error("Unknown Music action");
    }
    return {requested: request.action};
}

function run(argv) {
    const request = JSON.parse(argv[0]);
    return JSON.stringify(request.app === "Photos" ? photos(request) : music(request));
}
