package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.IOException;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Public Kuaishou live directory and room-page playback adapter. */
class KuaishouProvider extends PlatformSupport {
    private static final String ORIGIN = "https://live.kuaishou.com";
    private static final List<Category> TYPES = List.of(
            new Category("1", "热门"), new Category("2", "网游"), new Category("3", "单机"),
            new Category("4", "手游"), new Category("5", "棋牌"), new Category("6", "娱乐"),
            new Category("7", "综合"), new Category("8", "文化"));
    private static final int PAGE_SIZE = 20;

    @Override public String id() { return "kuaishou"; }
    @Override public String name() { return "快手"; }
    @Override protected Map<String, String> headers() {
        return Map.of("User-Agent", UA, "Referer", ORIGIN + "/",
                "Accept", "application/json, text/plain, */*");
    }

    @Override protected List<Category> fetchCategories() throws Exception {
        List<Category> result = new ArrayList<>();
        for (Category type : TYPES) {
            JsonObject root = get(url(ORIGIN + "/live_api/category/data",
                    Map.of("type", type.id(), "page", "1", "size", "30")));
            JsonObject data = obj(root, "data");
            JsonArray rows = arr(data, "list");
            for (JsonElement item : rows) {
                if (!item.isJsonObject()) continue;
                JsonObject row = item.getAsJsonObject();
                String child = first(row, "id", "gameId", "categoryId");
                String label = first(row, "name", "gameName", "categoryName");
                if (child.matches("[0-9]{1,12}") && !label.isBlank())
                    result.add(new Category(type.id() + ":" + child, label));
            }
        }
        require(!result.isEmpty(), "KUAISHOU_CATEGORY_SCHEMA");
        return List.copyOf(result);
    }

    @Override public Page rooms(String category, int page) throws Exception {
        require(page >= 1 && page <= 1000, "INVALID_PAGE");
        if (category == null || category.isBlank()) return homePage(page);
        String[] identity = category.split(":", 2);
        require(identity.length == 2 && TYPES.stream().anyMatch(item -> item.id().equals(identity[0]))
                && identity[1].matches("[0-9]{1,12}"), "KUAISHOU_CATEGORY_IDENTITY");
        String endpoint = identity[1].length() < 7 ? "/live_api/gameboard/list"
                : "/live_api/non-gameboard/list";
        JsonObject root = get(url(ORIGIN + endpoint, Map.of(
                "filterType", "0", "pageSize", Integer.toString(PAGE_SIZE),
                "gameId", identity[1], "page", Integer.toString(page))));
        JsonArray rows = arr(obj(root, "data"), "list");
        require(root.has("data") && (rows.size() > 0 || num(obj(root, "data"), "total") == 0),
                "KUAISHOU_ROOM_SCHEMA");
        List<Room> rooms = new ArrayList<>();
        for (JsonElement value : rows) if (value.isJsonObject()) {
            JsonObject row = value.getAsJsonObject();
            JsonObject author = obj(row, "author"), game = obj(row, "gameInfo");
            String id = str(author, "id");
            if (!id.matches("[1-9][0-9]{0,20}")) continue;
            String title = first(row, "caption", "title");
            if (title.isBlank()) title = str(author, "description").replace('\n', ' ');
            rooms.add(new Room(id(), id, title, image(first(row, "poster", "cover")),
                    str(author, "name"), false));
        }
        return new Page(List.copyOf(rooms), rows.size() >= PAGE_SIZE);
    }

    private Page homePage(int page) throws Exception {
        require(page == 1, "KUAISHOU_HOME_PAGING_UNSUPPORTED");
        JsonObject root = get(ORIGIN + "/live_api/home/list");
        JsonArray groups = arr(obj(root, "data"), "list");
        require(!groups.isEmpty(), "KUAISHOU_HOME_SCHEMA");
        LinkedHashMap<String, Room> unique = new LinkedHashMap<>();
        for (JsonElement group : groups) if (group.isJsonObject()) {
            for (JsonElement game : arr(group.getAsJsonObject(), "gameLiveInfo")) {
                if (!game.isJsonObject()) continue;
                for (JsonElement value : arr(game.getAsJsonObject(), "liveInfo")) {
                    if (!value.isJsonObject()) continue;
                    JsonObject row = value.getAsJsonObject(), author = obj(row, "author");
                    String room = str(author, "id");
                    if (!room.matches("[1-9][0-9]{0,20}")) continue;
                    JsonObject info = obj(row, "gameInfo");
                    unique.putIfAbsent(room, new Room(id(), room,
                            str(author, "description").replace('\n', ' '),
                            image(first(info, "poster", "cover")), str(author, "name"), false));
                }
            }
        }
        List<Room> all = new ArrayList<>(unique.values());
        int start = Math.min(all.size(), (page - 1) * 30), end = Math.min(all.size(), start + 30);
        return new Page(List.copyOf(all.subList(start, end)), end < all.size());
    }

    @Override public Play play(String room) throws Exception {
        require(room.matches("[1-9][0-9]{0,20}"), "INVALID_ROOM_ID");
        String html = text(ORIGIN + "/u/" + room, headers());
        JsonObject state;
        try {
            state = JsonParser.parseString(objectAfter(html, "window.__INITIAL_STATE__")).getAsJsonObject();
        } catch (RuntimeException error) {
            throw new IOException("KUAISHOU_ROOM_SCHEMA", error);
        }
        JsonArray list = arr(obj(state, "liveroom"), "playList");
        JsonObject selected = null;
        for (JsonElement item : list) {
            if (!item.isJsonObject()) continue;
            JsonObject row = item.getAsJsonObject();
            if (str(obj(row, "author"), "id").equals(room)) { selected = row; break; }
        }
        require(selected != null, "KUAISHOU_ROOM_IDENTITY");
        JsonObject stream = obj(selected, "liveStream");
        Object living = selected.has("isLiving") ? selected.get("isLiving").getAsString() : "";
        require("true".equalsIgnoreCase(String.valueOf(living)) || "1".equals(String.valueOf(living)),
                "KUAISHOU_NOT_LIVE");
        List<Stream> streams = parseStreams(stream.get("playUrls"));
        require(!streams.isEmpty(), "KUAISHOU_MEDIA_UNAVAILABLE");
        return playable(streams, headers());
    }

    private static List<Stream> parseStreams(JsonElement raw) {
        List<JsonObject> descriptors = new ArrayList<>();
        if (raw != null && raw.isJsonArray()) {
            for (JsonElement item : raw.getAsJsonArray()) if (item.isJsonObject()) descriptors.add(item.getAsJsonObject());
        } else if (raw != null && raw.isJsonObject()) descriptors.add(raw.getAsJsonObject());
        Map<String, Stream> merged = new LinkedHashMap<>();
        for (JsonObject descriptor : descriptors) {
            JsonObject codec = descriptor;
            for (String key : List.of("h264", "avc", "hevc", "h265")) {
                JsonObject candidate = obj(descriptor, key);
                if (!arr(obj(candidate, "adaptationSet"), "representation").isEmpty()) codec = candidate;
            }
            JsonArray adaptation = arr(obj(codec, "adaptationSet"), "representation");
            if (adaptation.isEmpty()) adaptation = arr(codec, "representation");
            for (JsonElement item : adaptation) {
                if (!item.isJsonObject()) continue;
                JsonObject representation = item.getAsJsonObject();
                String address = str(representation, "url");
                if (!(address.startsWith("https://") || address.startsWith("http://"))) continue;
                String label = first(representation, "name", "shortName", "qualityType");
                if (label.isBlank()) label = "清晰度 " + first(representation, "level", "bitrate");
                if (codec.has("hevc") || codec.has("h265")) label += " · H.265";
                merged.putIfAbsent(label + "\n" + address, new Stream(address, label));
            }
        }
        return List.copyOf(merged.values());
    }

    private static String image(String value) {
        if (value == null || value.isBlank()) return "";
        String lower = value.toLowerCase(Locale.ROOT);
        return lower.matches(".*\\.(jpg|jpeg|png|webp|gif|avif)(\\?.*)?$") ? value : value + ".jpg";
    }
    private static String first(JsonObject row, String... keys) {
        for (String key : keys) {
            String value = str(row, key);
            if (!value.isBlank()) return value;
        }
        return "";
    }
}
