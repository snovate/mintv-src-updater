package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** SHOWROOM public live catalogue. The upstream snapshot is paged locally. */
class ShowroomProvider extends PlatformSupport {
    private static final String ORIGIN = "https://www.showroom-live.com";
    private volatile JsonArray catalog;
    private volatile long catalogAt;
    public String id() { return "showroom"; }
    public String name() { return "SHOWROOM"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", ORIGIN + "/");
    }
    private synchronized JsonArray catalog() throws Exception {
        if (catalog != null && System.currentTimeMillis() - catalogAt < 30000) return catalog;
        JsonObject root = get(ORIGIN + "/api/live/onlives");
        require(root.has("onlives") && root.get("onlives").isJsonArray(), "SHOWROOM_CATALOG_SCHEMA");
        JsonArray fresh = root.getAsJsonArray("onlives");
        require(!fresh.isEmpty() && fresh.size() <= 128, "SHOWROOM_CATALOG_SCHEMA");
        catalog = fresh;
        catalogAt = System.currentTimeMillis();
        return fresh;
    }
    protected List<Category> fetchCategories() throws Exception {
        List<Category> result = new ArrayList<>();
        for (JsonElement element : catalog()) {
            JsonObject group = element.getAsJsonObject();
            String id = str(group, "genre_id"), name = str(group, "genre_name");
            if (id.matches("[0-9]+") && !name.isBlank()) result.add(new Category(id, name));
        }
        require(!result.isEmpty(), "SHOWROOM_CATEGORY_SCHEMA");
        return List.copyOf(result);
    }
    public Page rooms(String category, int page) throws Exception {
        require(page > 0 && page <= 1000, "INVALID_PAGE");
        require(category.isEmpty() || category.matches("[0-9]+"), "INVALID_CATEGORY");
        Map<String,Room> unique = new LinkedHashMap<>();
        JsonArray groups = catalog();
        // Genre zero is the native popular catalogue; use all genres only if absent.
        String selected = category;
        if (selected.isEmpty()) for (JsonElement element : groups)
            if (str(element.getAsJsonObject(), "genre_id").equals("0")) { selected = "0"; break; }
        for (JsonElement element : groups) {
            JsonObject group = element.getAsJsonObject();
            if (!selected.isEmpty() && !selected.equals(str(group, "genre_id"))) continue;
            for (JsonElement value : arr(group, "lives")) {
                JsonObject row = value.getAsJsonObject();
                String room = str(row, "room_id");
                if (!room.matches("[1-9][0-9]*")) continue; // upstream message cells have no room
                String owner = str(row, "main_name"), title = str(row, "telop");
                if (title.isBlank()) title = owner;
                String cover = str(row, "image_square");
                if (cover.isEmpty()) cover = str(row, "image");
                unique.putIfAbsent(room, new Room(id(), room, title, cover, owner));
            }
        }
        List<Room> all = new ArrayList<>(unique.values());
        int start = Math.min(all.size(), (page - 1) * 30), end = Math.min(all.size(), start + 30);
        return new Page(List.copyOf(all.subList(start, end)), end < all.size());
    }
    public Play play(String room) throws Exception {
        require(room.matches("[1-9][0-9]*"), "INVALID_ROOM_ID");
        JsonObject status = get(ORIGIN + "/api/live/live_info?room_id=" + room);
        require(str(status, "room_id").equals(room), "SHOWROOM_ROOM_IDENTITY");
        require(num(status, "live_status") == 2, "房间未开播");
        JsonObject root = get(ORIGIN + "/api/live/streaming_url?room_id=" + room + "&abr_available=1");
        List<Stream> lines = new ArrayList<>();
        for (JsonElement element : arr(root, "streaming_url_list")) {
            JsonObject row = element.getAsJsonObject();
            if (!Set.of("hls", "hls_all").contains(str(row, "type"))) continue;
            lines.add(new Stream(str(row, "url"), str(row, "label")));
        }
        return playable(lines, headers());
    }
}
