package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class TikTokProvider extends DirectRoomProvider {
    public String id() { return "tiktok"; }
    public String name() { return "TikTok LIVE"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Referer","https://www.tiktok.com/","Origin","https://www.tiktok.com"); }
    public Play play(String room) throws Exception {
        String user=room.startsWith("@")?room.substring(1):room;
        require(user.matches("[A-Za-z0-9_.]{1,64}"),"INVALID_ROOM_ID");
        JsonObject root=get(url("https://www.tiktok.com/api-live/user/room/",Map.of("aid","1988","sourceType","54",
                "staleTime","600000","uniqueId",user)));
        require(root.has("statusCode") && num(root,"statusCode")==0,"TIKTOK_RESPONSE");
        JsonObject data=obj(root,"data"), profile=obj(data,"user"), live=obj(data,"liveRoom");
        require(str(profile,"uniqueId").equalsIgnoreCase(user),"TIKTOK_ROOM_IDENTITY");
        require((live.has("status")?num(live,"status"):num(profile,"status"))==2,"TIKTOK_NOT_LIVE");
        require(!truth(profile,"secret") && num(live,"liveSubOnly")==0,"TIKTOK_RESTRICTED");
        if(live.has("paidEvent") && live.get("paidEvent").isJsonObject())
            require(num(obj(live,"paidEvent"),"paid_type")==0,"TIKTOK_PAID");
        List<Stream> streams=new ArrayList<>();
        for(String codec:List.of("streamData","hevcStreamData")) {
            String encoded=str(obj(obj(live,codec),"pull_data"),"stream_data");
            if(encoded.isEmpty()) continue;
            JsonObject qualities=obj(object(encoded),"data");
            for(var entry:qualities.entrySet()) {
                if(entry.getKey().equals("ao") || !entry.getValue().isJsonObject()) continue;
                JsonObject main=obj(entry.getValue().getAsJsonObject(),"main");
                for(String protocol:List.of("hls","flv")) {
                    String address=str(main,protocol);
                    if(mediaHost(address)) streams.add(new Stream(address,entry.getKey()+" "+codec+" "+protocol));
                }
            }
        }
        return playable(streams,headers());
    }
    static boolean mediaHost(String address) {
        return host(address,"tiktokcdn.com") || host(address,"tiktokv.com") || host(address,"tiktokcdn-us.com")
                || host(address,"tiktokcdn-eu.com") || host(address,"byteoversea.com")
                || host(address,"ibytedtos.com") || host(address,"muscdn.com");
    }
}
