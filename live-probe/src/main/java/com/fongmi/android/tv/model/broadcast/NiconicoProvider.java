package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class NiconicoProvider extends PureSupport {
    public String id() { return "niconico"; }
    public String name() { return "niconico"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Referer","https://live.nicovideo.jp/","Origin","https://live.nicovideo.jp"); }
    protected List<Category> fetchCategories() {
        return List.of(new Category("common","综合"),new Category("try","才艺"),new Category("live","游戏"),
                new Category("req","请求"),new Category("face","露脸"),new Category("totu","聊天"),new Category("vtuber","VTuber"));
    }
    public Page rooms(String category,int page) throws Exception {
        page(page);
        String tab=category.isEmpty()?"common":category;
        require(fetchCategories().stream().anyMatch(c->c.id().equals(tab)),"INVALID_CATEGORY");
        JsonObject root=get(url("https://live.nicovideo.jp/front/api/pages/recent/v1/programs",Map.of("tab",tab,
                "offset",Integer.toString(page-1),"sortOrder","recentDesc")));
        JsonObject meta=obj(root,"meta");
        require(num(meta,"statusCode")==200 && str(meta,"errorCode").equals("OK")
                && root.has("data") && root.get("data").isJsonArray() && meta.has("totalCount"),"NICO_DIRECTORY_SCHEMA");
        List<Room> rooms=new ArrayList<>();
        for(JsonElement raw:arr(root,"data")) {
            JsonObject row=raw.getAsJsonObject();
            if(!str(row,"liveCycle").equals("ON_AIR")) continue;
            String room=requiredText(row,"id");
            require(room.matches("lv[1-9][0-9]{0,17}") && str(row,"watchPageUrl").equals("https://live.nicovideo.jp/watch/"+room),
                    "NICO_ROOM_IDENTITY");
            rooms.add(new Room(id(),room,str(row,"title"),str(row,"listingThumbnail"),str(obj(row,"programProvider"),"name")));
        }
        return new Page(List.copyOf(rooms),num(meta,"totalCount")>page*70);
    }
    public Play play(String room) throws Exception {
        require(room.matches("lv[1-9][0-9]{0,17}"),"INVALID_ROOM_ID");
        var node=org.jsoup.Jsoup.parse(read("https://live.nicovideo.jp/watch/"+room)).select("script#embedded-data");
        require(node.size()==1,"NICO_WATCH_SCHEMA");
        JsonObject data=object(node.first().attr("data-props")),program=obj(data,"program"),access=obj(data,"userProgramWatch");
        require(str(program,"nicoliveProgramId").equals(room),"NICO_ROOM_IDENTITY");
        require(str(program,"status").equals("ON_AIR") && !truth(obj(obj(data,"programWatch"),"condition"),"needLogin")
                && !truth(access,"isCountryRestrictionTarget") && truth(access,"canWatch"),"NICO_NOT_PUBLIC_LIVE");
        JsonObject site=obj(data,"site");
        String socket=requiredText(obj(site,"relive"),"webSocketUrl");
        java.net.URI uri=java.net.URI.create(socket);
        require(uri.getScheme().equals("wss") && "a.live2.nicovideo.jp".equals(uri.getHost())
                && uri.getRawUserInfo()==null && uri.getPath().matches("/(?:unama/)?wsapi/v2/watch/[1-9][0-9]*")
                && num(site,"frontendId")>0,"NICO_SOCKET_IDENTITY");
        socket+=(socket.contains("?")?"&":"?")+"frontend_id="+num(site,"frontendId");
        LiveMediaLease lease=new LiveMediaLease(id()+"/"+room,headers());
        try {
            JsonObject grant=lease.openSocket(socket,Map.of("User-Agent",UA,"Origin","https://live.nicovideo.jp"),true);
            String master=requiredText(grant,"uri");
            okhttp3.HttpUrl parsed=okhttp3.HttpUrl.parse(master);
            require(parsed!=null && parsed.isHttps() && parsed.host().equals("livedelivery.dlive.nicovideo.jp")
                    && parsed.encodedPath().startsWith("/hls/playlists/") && parsed.encodedPath().endsWith(".m3u8"),"NICO_STREAM_ORIGIN");
            List<String> cookies=new ArrayList<>();
            for(JsonElement raw:arr(grant,"cookies")) {
                JsonObject cookie=raw.getAsJsonObject();
                String name=requiredText(cookie,"name"),value=str(cookie,"value"),domain=str(cookie,"domain"),path=str(cookie,"path");
                require(name.matches("[!#$%&'*+.^_`|~0-9A-Za-z-]+") && value.matches("[\\x21-\\x7e]*")
                        && !value.contains(";") && !value.contains("\"") && !value.contains("\\")
                        && Set.of("nicovideo.jp",".nicovideo.jp").contains(domain) && truth(cookie,"secure")
                        && path.startsWith("/hls/") && parsed.encodedPath().startsWith(path),"NICO_STREAM_COOKIE");
                cookies.add(name+"="+value);
            }
            lease.cookie(String.join("; ",cookies));
            return playable(List.of(new Stream(lease.relay(master),"HLS 自动")),headers());
        } catch(Exception error) {lease.close();throw error;}
    }
}
