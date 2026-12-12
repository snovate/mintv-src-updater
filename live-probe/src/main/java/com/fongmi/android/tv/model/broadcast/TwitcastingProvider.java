package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import org.jsoup.Jsoup;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** TwitCasting exposes a finite top window, not an unbounded page API. */
class TwitcastingProvider extends PlatformSupport {
    private static final String ORIGIN = "https://twitcasting.tv";
    public String id() { return "twitcasting"; }
    public String name() { return "TwitCasting"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", ORIGIN + "/", "Origin", ORIGIN);
    }
    protected String read(String address) throws Exception { return text(address, headers()); }
    private static boolean valid(String room) { return room.matches("(?:(?:c|g|f|ig):)?[a-z0-9_]{1,64}"); }
    protected List<Category> fetchCategories() throws Exception {
        var document = Jsoup.parse(read(ORIGIN + "/"));
        Map<String,Category> out = new LinkedHashMap<>();
        for (var link : document.select("a.tw-top-tab-item[data-channel]")) {
            String id = link.attr("data-channel");
            require(id.matches("[A-Za-z0-9_]{1,80}") && !link.text().isBlank(), "TWITCASTING_CATEGORY");
            out.putIfAbsent(id, new Category(id, link.text()));
        }
        require(!out.isEmpty(), "TWITCASTING_CATEGORY");
        return List.copyOf(out.values());
    }
    public Page rooms(String category, int page) throws Exception {
        require(category.isEmpty() || category.matches("[A-Za-z0-9_]{1,80}"), "INVALID_CATEGORY");
        require(page > 0 && page <= 10000, "INVALID_PAGE");
        if (page > 2) return new Page(List.of(), false);
        JsonObject root = get(url("https://frontendapi.twitcasting.tv/top/category",
                Map.of("id", category, "count", "60")));
        require(root.has("movies") && root.get("movies").isJsonArray(), "TWITCASTING_DIRECTORY");
        JsonArray rows = arr(root, "movies");
        require(rows.size() <= 60, "TWITCASTING_DIRECTORY_LIMIT");
        Map<String,Room> out = new LinkedHashMap<>();
        for (int index = (page - 1) * 30; index < Math.min(page * 30, rows.size()); index++) {
            JsonObject row = rows.get(index).getAsJsonObject();
            for (String flag : List.of("is_live", "is_locked", "is_group", "is_deleted"))
                require(row.has(flag) && row.get(flag).isJsonPrimitive()
                        && row.getAsJsonPrimitive(flag).isBoolean(), "TWITCASTING_ROOM_SCHEMA");
            if (!str(row, "is_live").equals("true") || !str(row, "is_locked").equals("false")
                    || !str(row, "is_group").equals("false") || !str(row, "is_deleted").equals("false")) continue;
            String id = str(row, "user_id"), movie = str(row, "id");
            require(valid(id) && movie.matches("[1-9][0-9]*")
                    && str(row, "live_url").equals("/" + id + "/movie/" + movie), "TWITCASTING_ROOM_IDENTITY");
            String title = str(row, "telop");
            if (title.isBlank()) title = str(row, "title");
            String cover = str(row, "thumbnail_url");
            if (cover.startsWith("//")) cover = "https:" + cover;
            out.putIfAbsent(id, new Room(id(), id, title, cover, str(row, "user_name")));
        }
        return new Page(List.copyOf(out.values()), page * 30 < rows.size());
    }
    public Play play(String room) throws Exception {
        require(valid(room), "INVALID_ROOM_ID");
        String page = read(ORIGIN + "/" + room);
        require(!page.contains("Enter the secret word to access"), "TWITCASTING_PASSWORD_REQUIRED");
        var doc = Jsoup.parse(page);
        var creators = doc.select("meta[name=twitter:creator]");
        var header = doc.selectFirst(".tw-user-header");
        require(creators.size() == 1 && creators.get(0).attr("content").equalsIgnoreCase(room)
                && header != null && header.attr("data-user-id").equalsIgnoreCase(room),
                "TWITCASTING_ROOM_IDENTITY");
        JsonObject body = get(url(ORIGIN + "/streamserver.php",
                Map.of("target", room, "mode", "client", "player", "pc_web")));
        JsonObject movie = obj(body, "movie");
        require(str(movie, "live").equals("true"), "TWITCASTING_NOT_LIVE");
        String movieId = str(movie, "id");
        require(movieId.matches("[1-9][0-9]*"), "TWITCASTING_MOVIE");
        JsonObject streams = obj(obj(body, "tc-hls"), "streams");
        List<Stream> lines = new ArrayList<>();
        for (String quality : List.of("high", "medium", "low")) {
            if (!streams.has(quality)) continue;
            String address = str(streams, quality);
            okhttp3.HttpUrl link = okhttp3.HttpUrl.parse(address);
            require(link != null && link.isHttps() && link.username().isEmpty() && link.password().isEmpty()
                    && (link.host().equals("twitcasting.tv") || link.host().endsWith(".twitcasting.tv"))
                    && link.encodedPath().matches("/tc\\.livehls/v1/streams/" + movieId
                        + "/hls/[0-9]+\\.[0-9]+/media\\.m3u8"), "TWITCASTING_MEDIA_IDENTITY");
            lines.add(new Stream(address, quality));
        }
        return playable(lines, headers());
    }
}
