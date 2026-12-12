package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class TwitchProvider extends PureSupport {
    private final String device=UUID.randomUUID().toString().replace("-","");
    private volatile String integrity="";
    private final Map<String,Map<Integer,String>> cursors=new HashMap<>();
    public String id() { return "twitch"; }
    public String name() { return "Twitch"; }
    protected Map<String,String> headers() {
        Map<String,String> headers=new HashMap<>(Map.of("User-Agent",UA,"Client-ID","kimne78kx3ncx6brgo4mv6wki5h1ko",
                "Origin","https://www.twitch.tv","Referer","https://www.twitch.tv/","X-Device-Id",device));
        if(!integrity.isEmpty()) headers.put("Client-Integrity",integrity);
        return Map.copyOf(headers);
    }
    protected JsonObject gql(String operation,String hash,Map<String,?> variables) throws Exception {
        JsonObject request=jsonObject(Map.of("operationName",operation,"variables",variables,
                "extensions",Map.of("persistedQuery",Map.of("version",1,"sha256Hash",hash))));
        JsonObject root=send("https://gql.twitch.tv/gql",request);
        if(root.has("errors") && root.toString().toLowerCase(Locale.ROOT).contains("integrity")) {
            integrity="";
            integrity=requiredText(send("https://gql.twitch.tv/integrity",new JsonObject()),"token");
            root=send("https://gql.twitch.tv/gql",request);
        }
        require(!root.has("errors") && root.has("data"),"TWITCH_GQL_RESPONSE");
        return obj(root,"data");
    }
    protected List<Category> fetchCategories() throws Exception {
        List<Category> result=new ArrayList<>();
        String cursor="";
        for(int page=1;page<=100;page++) {
            Map<String,Object> vars=new LinkedHashMap<>(Map.of("limit",100,"options",Map.of("sort","VIEWER_COUNT",
                    "recommendationsContext",Map.of("platform","web"),"requestID","JIRA-VXP-2397","tags",List.of())));
            if(!cursor.isEmpty()) vars.put("cursor",cursor);
            JsonObject connection=obj(gql("BrowsePage_AllDirectories","2f67f71ba89f3c0ed26a141ec00da1defecb2303595f5cda4298169549783d9e",vars),"directoriesWithTags");
            require(connection.has("edges"),"TWITCH_CATEGORY_SCHEMA");
            JsonArray edges=arr(connection,"edges");
            for(JsonElement raw:edges) {
                JsonObject row=obj(raw.getAsJsonObject(),"node");
                result.add(new Category(requiredText(row,"slug"),requiredText(row,"displayName")));
            }
            if(!truth(obj(connection,"pageInfo"),"hasNextPage") || edges.isEmpty()) break;
            String next=requiredText(edges.get(edges.size()-1).getAsJsonObject(),"cursor");
            require(!next.equals(cursor),"TWITCH_CURSOR_REPEATED");
            cursor=next;
        }
        return List.copyOf(result);
    }
    public synchronized Page rooms(String category,int page) throws Exception {
        page(page);
        // Pure's recommendation route is the Just Chatting directory.
        String slug=category.isEmpty()?"just-chatting":category;
        require(slug.matches("[A-Za-z0-9-]{1,128}"),"INVALID_CATEGORY");
        Map<Integer,String> state=cursors.computeIfAbsent(slug,k->new HashMap<>());
        if(page==1) state.clear();
        state.put(1,"");
        for(int p=1;p<page;p++) if(!state.containsKey(p+1) && !load(slug,p,state).more()) return new Page(List.of(),false);
        return load(slug,page,state);
    }
    private Page load(String slug,int page,Map<Integer,String> state) throws Exception {
        require(state.containsKey(page),"TWITCH_CURSOR_MISSING");
        Map<String,Object> vars=new LinkedHashMap<>(Map.of("imageWidth",640,"slug",slug,"limit",30,
                "sortTypeIsRecency",false,"includeCostreaming",true,"options",Map.of("sort","VIEWER_COUNT",
                        "recommendationsContext",Map.of("platform","web"),"requestID","JIRA-VXP-2397",
                        "tags",List.of(),"broadcasterLanguages",List.of(),"systemFilters",List.of())));
        if(!state.get(page).isEmpty()) vars.put("cursor",state.get(page));
        JsonObject connection=obj(obj(gql("DirectoryPage_Game",
                "76cb069d835b8a02914c08dc42c421d0dafda8af5b113a3f19141824b901402f",vars),"game"),"streams");
        require(connection.has("edges"),"TWITCH_DIRECTORY_SCHEMA");
        JsonArray edges=arr(connection,"edges");
        List<Room> rooms=new ArrayList<>();
        for(JsonElement raw:edges) {
            JsonObject node=obj(raw.getAsJsonObject(),"node"), owner=obj(node,"broadcaster");
            rooms.add(new Room(id(),requiredText(owner,"login"),str(node,"title"),str(node,"previewImageURL"),str(owner,"displayName")));
        }
        boolean more=!edges.isEmpty() && truth(obj(connection,"pageInfo"),"hasNextPage");
        if(more) {
            String next=requiredText(edges.get(edges.size()-1).getAsJsonObject(),"cursor");
            require(!next.equals(state.get(page)),"TWITCH_CURSOR_REPEATED");
            state.put(page+1,next);
        }
        return new Page(List.copyOf(rooms),more);
    }
    public Play play(String room) throws Exception {
        require(room.matches("[a-zA-Z0-9_]{1,64}"),"INVALID_ROOM_ID");
        JsonObject token=obj(gql("PlaybackAccessToken",
                "ed230aa1e33e07eebb8928504583da78a5173989fadfb1ac94be06a04f3cdbe9",
                Map.of("isLive",true,"login",room,"isVod",false,"vodID","","playerType","site","isClip",false,"clipID","","platform","site")),
                "streamPlaybackAccessToken");
        String value=requiredText(token,"value"), signature=requiredText(token,"signature");
        JsonObject claims=object(value);
        require(str(claims,"channel").equalsIgnoreCase(room),"TWITCH_TOKEN_IDENTITY");
        String address=url("https://usher.ttvnw.net/api/channel/hls/"+room+".m3u8",
                Map.of("sig",signature,"token",value,"allow_source","true","playlist_include_framerate","true",
                        "platform","web","player_backend","mediaplayer"));
        require(read(address).stripLeading().startsWith("#EXTM3U"),"TWITCH_MEDIA_RESPONSE");
        return playable(List.of(new Stream(address,"自动")),headers());
    }
}
