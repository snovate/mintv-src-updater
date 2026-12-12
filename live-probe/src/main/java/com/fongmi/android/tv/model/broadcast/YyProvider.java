package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.IOException;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** YY public category directory, room pagination and stream-manager playback. */
class YyProvider extends PlatformSupport {
    private static final String WEB = "https://www.yy.com";
    private static final String STREAM = "https://stream-manager.yy.com/v3/channel/streams";
    private static final int PAGE_SIZE = 30;
    @Override public String id() { return "yy"; }
    @Override public String name() { return "YY直播"; }
    @Override protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Accept", "application/json, text/plain, */*",
                "Origin", WEB, "Referer", WEB + "/");
    }
    protected String read(String address, Map<String,String> requestHeaders) throws IOException {
        return text(address, requestHeaders);
    }
    protected JsonObject streamRequest(String address, String body, Map<String,String> requestHeaders) throws IOException {
        return postJson(address, body, requestHeaders);
    }

    @Override protected List<Category> fetchCategories() throws Exception {
        JsonObject root = get(WEB + "/yyweb/module/data/header");
        JsonArray tabs = arr(root, "categoryTabs");
        List<Category> result = new ArrayList<>();
        for (JsonElement entry : tabs) {
            if (!entry.isJsonObject()) continue;
            JsonObject tab = entry.getAsJsonObject();
            String parent = first(tab, "id"), title = first(tab, "title");
            if (parent.isBlank() || title.isBlank()) continue;
            JsonArray children = arr(get(url(WEB + "/c/yycom/category/getCategory.action",
                    Map.of("parentId", parent))), "data");
            for (JsonElement childValue : children) {
                if (!childValue.isJsonObject()) continue;
                JsonObject child = childValue.getAsJsonObject();
                String childId = first(child, "id"), name = first(child, "title"), route = first(child, "url");
                if (childId.isBlank() || name.isBlank() || route.isBlank()) continue;
                String page = read(normalize(route), headers());
                java.util.regex.Matcher matcher = java.util.regex.Pattern.compile(
                        "pageInfo\\s*=\\s*\\{[\\s\\S]*?moduleId\\s*:\\s*['\"]?(-?[0-9]+)['\"]?"
                                + "[\\s\\S]*?biz\\s*:\\s*['\"]([^'\"]+)['\"]"
                                + "[\\s\\S]*?subBiz\\s*:\\s*['\"]([^'\"]+)['\"]").matcher(page);
                if (matcher.find()) result.add(new Category(parent + "|" + childId + "|"
                        + matcher.group(1) + "|" + matcher.group(2) + "|" + matcher.group(3), name));
            }
        }
        require(!result.isEmpty(), "YY_CATEGORY_SCHEMA");
        return List.copyOf(result);
    }

    @Override public Page rooms(String category, int page) throws Exception {
        require(page >= 1 && page <= 10000, "INVALID_PAGE");
        require(category != null && category.matches("-?[0-9]+\\|[^|]+\\|-?[0-9]+\\|[^|]+\\|[^|]+"),
                "YY_CATEGORY_IDENTITY");
        String[] route = category.split("\\|", -1);
        JsonObject root = get(url(WEB + "/more/page.action", Map.of(
                "page", Integer.toString(page), "pageSize", Integer.toString(PAGE_SIZE),
                "moduleId", route[2], "biz", route[3], "subBiz", route[4])));
        JsonObject data = obj(root, "data");
        JsonArray rows = arr(data, "data");
        List<Room> result = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (JsonElement element : rows) {
            if (!element.isJsonObject()) continue;
            JsonObject row = element.getAsJsonObject();
            String sid = first(row, "sid"), uid = first(row, "uid");
            if (!sid.matches("[1-9][0-9]{0,19}") || !seen.add(sid)) continue;
            result.add(new Room(id(), sid, stripLiveSuffix(str(row, "desc")),
                    image(first(row, "thumb2", "thumb")), first(row, "name"), false));
        }
        boolean more = rows.size() >= PAGE_SIZE;
        return new Page(List.copyOf(result), more);
    }

    @Override public Play play(String room) throws Exception {
        require(room != null && room.matches("[1-9][0-9]{0,19}"), "YY_ROOM_ID");
        long sequence = System.currentTimeMillis();
        JsonObject body = new JsonObject();
        JsonObject head = new JsonObject();
        head.addProperty("seq", sequence); head.addProperty("appidstr", "0"); head.addProperty("bidstr", "121");
        head.addProperty("cidstr", room); head.addProperty("sidstr", room); head.addProperty("uid64", 0);
        head.addProperty("client_type", 108); head.addProperty("client_ver", "5.23.0-beta.2");
        head.addProperty("stream_sys_ver", 1); head.addProperty("app", "yylive_web");
        head.addProperty("playersdk_ver", "5.23.0-beta.2"); head.addProperty("thundersdk_ver", "0");
        head.addProperty("streamsdk_ver", "5.23.0-beta.2");
        body.add("head", head);
        JsonObject attr = new JsonObject();
        attr.addProperty("client", "web"); attr.addProperty("model", "web0"); attr.addProperty("os", "chrome");
        attr.addProperty("osversion", "128.0.0.0"); attr.addProperty("width", "1366");
        attr.addProperty("height", "768"); attr.addProperty("client_type", 8); attr.addProperty("h265", 0);
        body.add("client_attribute", attr);
        JsonObject avp = new JsonObject();
        avp.addProperty("version", 1); avp.addProperty("client_type", 8); avp.addProperty("service_type", 0);
        avp.addProperty("send_time", sequence / 1000); avp.addProperty("line_seq", -1);
        avp.addProperty("gear", 1); avp.addProperty("ssl", 1); avp.addProperty("stream_format", 0);
        body.add("avp_parameter", avp);
        String query = url(STREAM, Map.of("uid", "0", "cid", room, "sid", room, "appid", "0",
                "sequence", Long.toString(sequence), "encode", "json"));
        JsonObject root = streamRequest(query, body.toString(), Map.of("User-Agent", UA, "Origin", WEB,
                "Referer", WEB + "/" + room, "Content-Type", "text/plain;charset=UTF-8"));
        JsonArray streams = arr(obj(root, "channel_stream_info"), "streams");
        JsonObject avpInfo = obj(root, "avp_info_res");
        JsonObject lineAddresses = obj(avpInfo, "stream_line_addr");
        List<Stream> result = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        String qualityLabel = "";
        for (JsonElement element : streams) {
            if (!element.isJsonObject()) continue;
            JsonObject row = element.getAsJsonObject();
            String json = str(row, "json");
            if (json.isBlank()) continue;
            try {
                JsonObject decoded = JsonParser.parseString(json).getAsJsonObject();
                JsonObject quality = obj(decoded, "gear_info");
                String gear = str(quality, "gear");
                if (gear.isBlank()) continue;
                qualityLabel = first(quality, "name") + " " + gear;
            } catch (RuntimeException ignored) {}
        }
        for (Map.Entry<String, JsonElement> entry : lineAddresses.entrySet()) {
            if (!entry.getValue().isJsonObject()) continue;
            JsonObject cdn = obj(entry.getValue().getAsJsonObject(), "cdn_info");
            String address = first(cdn, "url");
            okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(address);
            if (parsed == null || !parsed.isHttps() || !seen.add(address)) continue;
            result.add(new Stream(address, qualityLabel.isBlank() ? "YY直播" : qualityLabel));
        }
        require(!result.isEmpty(), "YY_MEDIA_UNAVAILABLE");
        return playable(result, headers());
    }

    private static String normalize(String value) {
        if (value.startsWith("//")) return "https:" + value;
        if (value.startsWith("http://")) return "https://" + value.substring(7);
        return value;
    }
    private static String image(String value) {
        String normalized = normalize(value);
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(normalized);
        return parsed != null && parsed.isHttps() ? normalized : "";
    }
    private static String stripLiveSuffix(String value) {
        String suffix = "正在直播";
        return value.endsWith(suffix) ? value.substring(0, value.length() - suffix.length()).trim() : value;
    }
    private static String first(JsonObject row, String... keys) {
        for (String key : keys) { String value = str(row, key); if (!value.isBlank()) return value; }
        return "";
    }
}
