package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import org.jsoup.Jsoup;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Steam's anonymous broadcast directory and HLS master contract. */
class SteamBroadcastProvider extends PlatformSupport {
    private static final String ORIGIN = "https://steamcommunity.com";
    public String id() { return "steambroadcast"; }
    public String name() { return "Steam直播"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Accept-Language", "en-US,en;q=0.9",
                "Referer", ORIGIN + "/?subsection=broadcasts", "X-Requested-With", "XMLHttpRequest");
    }
    protected String read(String address, Map<String,String> requestHeaders) throws Exception {
        return text(address, requestHeaders);
    }
    protected List<Category> fetchCategories() throws Exception {
        // The documented anonymous public listing is a trending feed, not a taxonomy.
        String html = read(ORIGIN + "/apps/allcontenthome?l=english&browsefilter=trend"
                + "&appHubSubSection=13&forceanon=1&p=1&broadcastsoffset=0&numperpage=10", headers());
        List<JsonObject> rows = cards(html);
        require(!rows.isEmpty(), "STEAM_DIRECTORY_EMPTY");
        return List.of(new Category("trend", "热门直播"));
    }
    private List<JsonObject> cards(String html) {
        List<JsonObject> result = new ArrayList<>();
        var document = Jsoup.parse(html);
        for (var card : document.select(".Broadcast_Card")) {
            String href = card.select("a[href*=/broadcast/watch/]").attr("href");
            var match = java.util.regex.Pattern.compile("/broadcast/watch/([0-9]{5,20})").matcher(href);
            if (!match.find()) continue;
            String steam = match.group(1);
            String title = card.select(".apphub_CardContentType").text();
            if (title.isBlank()) title = card.select(".apphub_CardContentTitle").text();
            String owner = card.select(".apphub_CardContentAuthorName").text();
            String cover = card.select(".apphub_CardContentPreviewImage").attr("src");
            result.add(JsonParser.parseString("{\"id\":\"" + steam + "\",\"title\":\"" + escape(title)
                    + "\",\"owner\":\"" + escape(owner) + "\",\"cover\":\"" + escape(cover) + "\"}").getAsJsonObject());
        }
        return result;
    }
    private String escape(String text) { return text.replace("\\", "\\\\").replace("\"", "\\\""); }
    public Page rooms(String category, int page) throws Exception {
        require(category.isEmpty() || category.equals("trend"), "INVALID_CATEGORY");
        require(page > 0 && page <= 10000, "INVALID_PAGE");
        String address = ORIGIN + "/apps/allcontenthome?l=english&browsefilter=trend"
                + "&appHubSubSection=13&forceanon=1&p=" + page + "&broadcastsoffset=" + ((page - 1) * 10)
                + "&numperpage=10";
        List<Room> out = new ArrayList<>();
        for (JsonObject row : cards(read(address, headers()))) {
            out.add(new Room(id(), str(row, "id"), str(row, "title"),
                    str(row, "cover"), str(row, "owner")));
        }
        return new Page(List.copyOf(out), out.size() == 10);
    }
    public Play play(String room) throws Exception {
        require(room.matches("[0-9]{5,20}"), "INVALID_ROOM_ID");
        Map<String,String> roomHeaders = Map.of("User-Agent", UA, "Accept-Language", "en-US,en;q=0.9",
                "Referer", ORIGIN + "/broadcast/watch/" + room);
        String html = read(ORIGIN + "/broadcast/watch/" + room, roomHeaders);
        var doc = Jsoup.parse(html);
        String config = doc.select("#application_config").attr("data-broadcastsinfo");
        require(!config.isBlank(), "STEAM_WATCH_IDENTITY");
        JsonObject metadata = JsonParser.parseString(config).getAsJsonObject();
        require(str(metadata, "steamid").equals(room), "STEAM_WATCH_IDENTITY");
        JsonObject payload = get(url(ORIGIN + "/broadcast/getbroadcastmpd/",
                Map.of("broadcastid", "0", "steamid", room, "viewertoken", "0", "sessionid", "")));
        String success = str(payload, "success");
        require(success.equals("ready") || success.equals("missing_subscription"), "STEAM_NOT_LIVE");
        String media = str(payload, "hls_url");
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(media);
        require(parsed != null && parsed.isHttps() && parsed.host().endsWith(".steamcontent.com")
                && parsed.encodedPath().matches("/broadcast/" + room + "/[1-9][0-9]*/hls_manifest/0/"
                    + java.util.regex.Pattern.quote(parsed.host()) + "/master\\.m3u8"),
                "STEAM_MEDIA_IDENTITY");
        String auth = str(payload, "cdn_auth_url_parameters").replaceFirst("^[?&]+", "");
        if (!auth.isBlank()) media += (media.contains("?") ? "&" : "?") + auth;
        return playable(List.of(new Stream(media, "HLS")), Map.of("User-Agent", UA,
                "Origin", ORIGIN, "Referer", ORIGIN + "/broadcast/watch/" + room));
    }
}
