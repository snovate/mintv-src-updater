package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Transport hooks shared only by the additional Pure live adapters. */
abstract class PureSupport extends PlatformSupport {
    protected String read(String address) throws Exception { return text(address, headers()); }
    protected JsonObject form(String address, Map<String, String> fields) throws Exception {
        return post(address, encode(fields), headers());
    }
    protected JsonObject send(String address, JsonObject body) throws Exception {
        return postJson(address, body.toString(), headers());
    }
    static String encode(Map<String, String> fields) {
        return fields.entrySet().stream().map(e -> java.net.URLEncoder.encode(e.getKey(), StandardCharsets.UTF_8)
                + "=" + java.net.URLEncoder.encode(e.getValue(), StandardCharsets.UTF_8))
                .collect(java.util.stream.Collectors.joining("&"));
    }
    static boolean truth(JsonObject row, String key) {
        return str(row, key).equals("true") || str(row, key).equals("1");
    }
    static String image(String value) { return value.startsWith("//") ? "https:" + value : value; }
    static void page(int value) throws Exception { require(value > 0 && value <= 10000, "INVALID_PAGE"); }
    static void number(String value) throws Exception { require(value.matches("[1-9][0-9]{0,31}"), "INVALID_ROOM_ID"); }
    static JsonObject object(String value) { return JsonParser.parseString(value).getAsJsonObject(); }
    static JsonObject jsonObject(Object value) { return new Gson().toJsonTree(value).getAsJsonObject(); }
    static boolean host(String address, String domain) {
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(address);
        return parsed != null && parsed.username().isEmpty() && parsed.password().isEmpty()
                && (parsed.host().equals(domain) || parsed.host().endsWith("." + domain));
    }
    static String requiredText(JsonObject row, String key) throws Exception {
        String value = str(row, key);
        require(!value.isBlank(), "MISSING_" + key);
        return value;
    }
}
