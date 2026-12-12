package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class PandaLiveProvider extends PureSupport {
    public String id() { return "pandalive"; }
    public String name() { return "PandaTV"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Origin","https://www.pandalive.co.kr","Referer","https://www.pandalive.co.kr/live"); }
    protected List<Category> fetchCategories() { return List.of(new Category("hot","热门")); }
    private JsonObject request(String path,Map<String,String> fields) throws Exception {
        JsonObject root=form("https://api.pandalive.co.kr"+path,fields);
        require(truth(root,"result"),"PANDA_RESPONSE");
        return root;
    }
    public Page rooms(String category,int page) throws Exception {
        page(page);
        require(category.isEmpty() || category.equals("hot"),"INVALID_CATEGORY");
        JsonObject root=request("/v1/live/index",Map.of("offset",Integer.toString((page-1)*30),"limit","30","orderBy","hot"));
        require(root.has("list") && root.get("list").isJsonArray(),"PANDA_DIRECTORY_SCHEMA");
        JsonArray rows=arr(root,"list");
        List<Room> rooms=new ArrayList<>();
        for(JsonElement raw:rows) {
            JsonObject row=raw.getAsJsonObject();
            if(!truth(row,"isLive") || str(row,"onAirType").equals("rec") || str(row,"liveType").equals("rec")) continue;
            rooms.add(new Room(id(),requiredText(row,"userId"),str(row,"title"),
                    str(row,row.has("thumbUrl")?"thumbUrl":"ivsThumbnail"),str(row,"userNick"),truth(row,"isAdult")));
        }
        JsonObject paging=obj(root,"page");
        require(paging.has("total") && num(paging,"offset")==(page-1)*30 && num(paging,"limit")==30
                && num(paging,"page")==page,"PANDA_PAGE_IDENTITY");
        return new Page(List.copyOf(rooms),(page-1)*30+rows.size()<num(paging,"total"));
    }
    public Play play(String room) throws Exception {
        require(room.matches("[A-Za-z0-9_]{1,64}"),"INVALID_ROOM_ID");
        JsonObject member=request("/v1/member/bj",Map.of("userId",room,"info","media fanGrade"));
        JsonObject profile=obj(member,"bjInfo");
        require(str(profile,"id").equalsIgnoreCase(room),"PANDA_ROOM_IDENTITY");
        require(!obj(member,"media").isEmpty(),"PANDA_NOT_LIVE");
        JsonObject play=request("/v1/live/play",Map.of("action","watch","userId",room,"password","","shareLinkType",""));
        JsonObject media=obj(play,"media");
        require(str(media,"userId").equalsIgnoreCase(room)
                && str(media,"userIdx").equals(str(profile,"idx")),"PANDA_MEDIA_IDENTITY");
        require(truth(media,"isLive") && !truth(media,"isPw")
                && !str(media,"onAirType").equals("rec") && !str(media,"liveType").equals("rec"),"PANDA_NOT_PUBLIC_LIVE");
        if(truth(media,"isAdult")) require(LivePlatformEnvironment.adultUnlocked(),"ADULT_ACCESS_REQUIRED");
        List<Stream> streams=new ArrayList<>();
        JsonObject playlist=obj(play,"PlayList");
        for(String key:List.of("hls3","hls2","hls")) for(JsonElement raw:arr(playlist,key)) {
            String address=str(raw.getAsJsonObject(),"url");
            if(host(address,"live-video.net")) streams.add(new Stream(address,key));
        }
        return playable(streams,headers());
    }
}
