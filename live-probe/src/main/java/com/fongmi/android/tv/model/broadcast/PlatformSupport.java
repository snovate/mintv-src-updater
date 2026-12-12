package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

abstract class PlatformSupport implements RoomProvider {
    protected Map<String, String> headers() {
        return Map.of("User-Agent", UA);
    }
    protected JsonObject get(String url) throws IOException { return json(url, headers()); }
    protected abstract List<Category> fetchCategories() throws Exception;
    protected void refreshTransientState() {}
    /** Platform adapters may renew short-lived web signatures after a rejected response. */
    protected boolean transientFailure(Exception error) {
        String message=error.getMessage()==null?"":error.getMessage();
        return message.contains("HTTP_429")||message.contains("HTTP_403")||message.contains("HTTP_503")
                ||message.contains("DOUYIN_LIST_ERROR")||message.contains("DOUYIN_")||message.contains("BILIBILI_-403");
    }
    private volatile List<Category> categories;
    private volatile long categoryTime;
    final synchronized void invalidateCategories() {
        categoryTime = 0;
        refreshTransientState();
    }
    @Override public synchronized List<Category> categories() throws Exception {
        long now = System.currentTimeMillis();
        if (categories != null && now - categoryTime < 30 * 24 * 3600000L) return categories;
        if (categories == null) {
            try {
                JsonObject cached = LivePlatformEnvironment.categoryCache(id());
                List<Category> loaded = new ArrayList<>();
                for (JsonElement value : arr(cached, "list")) {
                    JsonObject row = value.getAsJsonObject();
                    loaded.add(new Category(str(row, "id"), str(row, "name")));
                }
                categories = List.copyOf(loaded);
                categoryTime = cached.has("at") ? cached.get("at").getAsLong() : 0;
                if (!categories.isEmpty() && now - categoryTime < 30 * 24 * 3600000L) return categories;
            } catch (RuntimeException ignored) {}
        }
        try {
            List<Category> fresh = fetchCategories();
            if (!fresh.isEmpty()) {
                categories = List.copyOf(fresh); categoryTime = now;
                JsonObject saved = new JsonObject();
                saved.addProperty("at", now); saved.add("list", new Gson().toJsonTree(categories));
                LivePlatformEnvironment.saveCategories(id(), saved);
            }
        } catch (Exception error) {
            if (categories == null || categories.isEmpty()) throw error;
            BroadcastTrace.log(id(), "category_stale", "", BroadcastTrace.now(), categories.size(), error.getClass().getSimpleName());
            if(transientFailure(error))categoryTime=0;
        }
        return categories == null ? List.of() : categories;
    }
    final void onTransientFailure(){refreshTransientState();}
    static String md5(String input) {
        try {
            byte[] bytes = java.security.MessageDigest.getInstance("MD5").digest(input.getBytes(StandardCharsets.UTF_8));
            StringBuilder out = new StringBuilder();
            for (byte b : bytes) out.append(String.format(Locale.ROOT, "%02x", b));
            return out.toString();
        } catch (Exception e) { throw new IllegalStateException(e); }
    }
    static String firstUrl(JsonObject object) {
        JsonArray urls = arr(object, "url_list");
        return urls.isEmpty() ? "" : urls.get(0).getAsString();
    }
    static void require(boolean condition, String message) throws IOException {
        if (!condition) throw new IOException(message);
    }
    static Play playable(List<Stream> lines, Map<String, String> headers) throws IOException {
        Set<String> seen = new HashSet<>();
        List<Stream> safe = lines.stream().filter(s -> s.url().startsWith("https://") || s.url().startsWith("http://"))
                .filter(s -> seen.add(s.url())).toList();
        require(!safe.isEmpty(), "房间未开播或平台未返回播放地址");
        return new Play(safe, headers);
    }
}
