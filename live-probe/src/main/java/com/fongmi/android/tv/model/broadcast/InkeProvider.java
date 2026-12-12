package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Anonymous Inke showcases. Finite collections have no fabricated next page. */
class InkeProvider extends PlatformSupport {
    private static final String API = "https://webapi.busi.inke.cn/web/";
    public String id() { return "inke"; }
    public String name() { return "映客"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", "https://www.inke.cn/", "Origin", "https://www.inke.cn");
    }
    private JsonObject data(String path) throws Exception {
        JsonObject response = get(API + path);
        require(response.has("error_code") && num(response, "error_code") == 0
                && response.has("data") && response.get("data").isJsonObject(), "INKE_SERVICE_ERROR");
        return response.getAsJsonObject("data");
    }
    protected List<Category> fetchCategories() throws Exception {
        List<Category> result = new ArrayList<>();
        for (JsonElement element : arr(data("Live_channel_pc"), "list")) {
            JsonObject row = element.getAsJsonObject();
            String id = str(row, "tab_key"), name = str(row, "channel_name");
            if (id.matches("[a-zA-Z0-9]{1,64}") && !name.isBlank()) result.add(new Category(id, name));
        }
        require(!result.isEmpty(), "INKE_CATEGORY_SCHEMA");
        return List.copyOf(result);
    }
    private List<JsonObject> showcase(String category) throws Exception {
        List<JsonObject> result = new ArrayList<>();
        if (category.isEmpty()) {
            for (JsonElement element : arr(data("Live_top_pc"), "list")) result.add(element.getAsJsonObject());
        } else {
            require(category.matches("[a-zA-Z0-9]{1,64}"), "INVALID_CATEGORY");
            boolean found = false;
            for (JsonElement element : arr(data("Live_channel_pc"), "list")) {
                JsonObject row = element.getAsJsonObject();
                if (!category.equals(str(row, "tab_key"))) continue;
                found = true;
                for (JsonElement child : arr(row, "list")) result.add(child.getAsJsonObject());
            }
            require(found, "INKE_CATEGORY_MISSING");
        }
        return result;
    }
    public Page rooms(String category, int page) throws Exception {
        require(page > 0, "INVALID_PAGE");
        if (page > 1) return new Page(List.of(), false);
        Map<String,Room> out = new LinkedHashMap<>();
        for (JsonObject row : showcase(category)) {
            String uid = str(row, "uid"), owner = str(row, "nick");
            require(uid.matches("[1-9][0-9]{0,17}") && !owner.isBlank(), "INKE_ROOM_SCHEMA");
            out.putIfAbsent(uid, new Room(id(), uid, owner, str(row, "portrait"), owner));
        }
        return new Page(List.copyOf(out.values()), false);
    }
    public Play play(String room) throws Exception {
        require(room.matches("[1-9][0-9]{0,17}"), "INVALID_ROOM_ID");
        JsonObject detail = data("live_share_pc?uid=" + room);
        String status = str(detail, "status");
        require(str(detail, "live_uid").equals(room)
                && (status.equals("1") || status.equals("true")), "INKE_NOT_LIVE");
        String broadcast = str(detail, "liveid");
        require(broadcast.matches("[1-9][0-9]{0,17}"), "INKE_BROADCAST_SCHEMA");
        // Independent public showcases: a failure of a fallback must not discard
        // a valid signed URL already returned by the preceding endpoint.
        Exception failure = null;
        for (String endpoint : List.of("Live_top_pc", "Live_channel_pc", "Live_hot_pc")) {
            try {
                List<JsonObject> candidates = new ArrayList<>();
                JsonObject body = data(endpoint);
                if (endpoint.equals("Live_hot_pc")) {
                    for (JsonElement group : obj(body, "list").asMap().values())
                        if (group.isJsonArray()) for (JsonElement row : group.getAsJsonArray())
                            candidates.add(row.getAsJsonObject());
                } else for (JsonElement item : arr(body, "list")) {
                    JsonObject row = item.getAsJsonObject();
                    if (endpoint.equals("Live_channel_pc"))
                        for (JsonElement child : arr(row, "list")) candidates.add(child.getAsJsonObject());
                    else candidates.add(row);
                }
                List<Stream> lines = matching(candidates, room, broadcast);
                if (!lines.isEmpty()) return playable(lines, headers());
            } catch (Exception error) {
                if (error instanceof java.io.InterruptedIOException || Thread.currentThread().isInterrupted()) throw error;
                failure = error;
            }
        }
        if (failure != null) throw failure;
        return playable(List.of(), headers());
    }
    private List<Stream> matching(List<JsonObject> candidates, String room, String broadcast) {
        List<Stream> lines = new ArrayList<>();
        for (JsonObject row : candidates) {
            if (!str(row, "uid").equals(room) || !str(row, "live_id").equals(broadcast)) continue;
            String address = str(row, "stream_addr");
            okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(address);
            if (parsed != null && parsed.host().equals("live-pull-ws.ikstatic.cn")
                    && parsed.encodedPath().equals("/live/" + broadcast + "_t.flv"))
                lines.add(new Stream(address, "FLV"));
        }
        return lines;
    }
}
