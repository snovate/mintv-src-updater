package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Picarto public directory and identity-bound load-balancer HLS resolution. */
class PicartoProvider extends PlatformSupport {
    private static final String API = "https://ptvintern.picarto.tv/api/";
    public String id() { return "picarto"; }
    public String name() { return "Picarto"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", "https://picarto.tv/", "Origin", "https://picarto.tv");
    }
    protected List<Category> fetchCategories() throws Exception {
        List<Category> out = new ArrayList<>();
        for (JsonElement value : arr(get(API + "languages-categories"), "categories")) {
            JsonObject row = value.getAsJsonObject();
            String id = str(row, "id"), name = str(row, "label");
            require(id.matches("[1-9][0-9]*") && !name.isBlank(), "PICARTO_CATEGORY");
            out.add(new Category(id, name));
        }
        require(!out.isEmpty(), "PICARTO_CATEGORY");
        return List.copyOf(out);
    }
    public Page rooms(String category, int page) throws Exception {
        require(page > 0 && page <= 10000, "INVALID_PAGE");
        require(category.isEmpty() || category.matches("[1-9][0-9]*"), "INVALID_CATEGORY");
        Map<String,String> query = new LinkedHashMap<>();
        query.put("first", "30"); query.put("page", "" + page);
        query.put("filter_params[adult]", "false");
        query.put("order_by[field]", "viewers"); query.put("order_by[order]", "DESC");
        query.put("type", "stream");
        if (!category.isEmpty()) {
            query.put("filter_params[languages]", "");
            query.put("filter_params[categories]", category + ": true");
        }
        JsonObject root = get(url(API + "explore", query));
        require(num(root, "current_page") == page && num(root, "per_page") == 30
                && num(root, "last_page") >= 1 && root.has("data") && root.get("data").isJsonArray(),
                "PICARTO_PAGINATION");
        Map<String,Room> out = new LinkedHashMap<>();
        for (JsonElement value : arr(root, "data")) {
            JsonObject row = value.getAsJsonObject();
            require(row.has("adult") && row.has("online"), "PICARTO_ROOM_SCHEMA");
            boolean adult = row.get("adult").getAsBoolean();
            if (!row.get("online").getAsBoolean() || str(row, "private").equals("true")) continue;
            String name = str(row, "name");
            require(name.matches("[A-Za-z0-9_]{1,50}"), "PICARTO_ROOM_IDENTITY");
            out.putIfAbsent(name.toLowerCase(Locale.ROOT), new Room(id(), name, str(row, "title"),
                    str(row, "image_thumbnail"), name, adult));
        }
        return new Page(List.copyOf(out.values()), page < num(root, "last_page"));
    }
    public Play play(String room) throws Exception {
        require(room.matches("[A-Za-z0-9_]{1,50}"), "INVALID_ROOM_ID");
        JsonObject root = get(API + "channel/detail/" + room), channel = obj(root, "channel");
        require(str(channel, "name").equalsIgnoreCase(room)
                && str(channel, "id").matches("[1-9][0-9]*"), "PICARTO_ROOM_IDENTITY");
        require(str(channel, "online").equals("true") && str(channel, "private").equals("false"),
                "PICARTO_NOT_PUBLIC_LIVE");
        if (str(channel, "adult").equals("true"))
            require(LivePlatformEnvironment.adultUnlocked(), "ADULT_ACCESS_REQUIRED");
        String origin = str(obj(root, "getLoadBalancerUrl"), "origin");
        require(origin.length() <= 63 && origin.matches("[a-z0-9]+(-[a-z0-9]+)*"), "PICARTO_ORIGIN");
        List<Stream> lines = new ArrayList<>();
        for (JsonElement value : arr(obj(root, "getMultiStreams"), "streams")) {
            JsonObject stream = value.getAsJsonObject();
            if (!str(stream, "channelId").equals(str(channel, "id"))) continue;
            String name = str(stream, "stream_name");
            require(name.matches("[A-Za-z0-9_+\\-]{1,150}"), "PICARTO_STREAM");
            lines.add(new Stream("https://" + origin + ".picarto.tv/stream/hls/" + name + "/index.m3u8", "HLS"));
        }
        require(lines.size() == 1, "PICARTO_STREAM_IDENTITY");
        return playable(lines, headers());
    }
}
