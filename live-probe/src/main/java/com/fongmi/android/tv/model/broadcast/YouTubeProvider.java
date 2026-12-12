package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class YouTubeProvider extends DirectRoomProvider {
    public String id() { return "youtube"; }
    public String name() { return "YouTube Live"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Referer","https://www.youtube.com/","Origin","https://www.youtube.com"); }
    protected JsonObject player(String video,String html) throws Exception {
        var key=java.util.regex.Pattern.compile("\"INNERTUBE_API_KEY\"\\s*:\\s*\"([^\"]+)\"").matcher(html);
        require(key.find(),"YOUTUBE_API_KEY_MISSING");
        return send(url("https://www.youtube.com/youtubei/v1/player",Map.of("key",key.group(1))),
                jsonObject(Map.of("videoId",video,"contentCheckOk",true,"racyCheckOk",true,"context",
                        Map.of("client",Map.of("clientName","ANDROID","clientVersion","21.08.266","platform","DESKTOP",
                                "clientScreen","EMBED","clientFormFactor","UNKNOWN_FORM_FACTOR","browserName","Chrome"),
                                "user",Map.of("lockedSafetyMode",false),"request",Map.of("useSsl",true)))));
    }
    public Play play(String room) throws Exception {
        require(room.matches("[A-Za-z0-9_-]{11}") || room.matches("UC[A-Za-z0-9_-]{22}")
                || room.matches("@[A-Za-z0-9_.-]{1,64}"),"INVALID_ROOM_ID");
        boolean channel=room.startsWith("@") || room.length()==24;
        String html=read(channel?"https://www.youtube.com/"+(room.startsWith("@")?room:"channel/"+room)+"/live"
                :url("https://www.youtube.com/watch",Map.of("v",room)));
        JsonObject initial=object(objectAfter(html,"ytInitialPlayerResponse"));
        String video=requiredText(obj(initial,"videoDetails"),"videoId");
        if(!channel) require(video.equals(room),"YOUTUBE_ROOM_IDENTITY");
        else if(room.startsWith("UC")) require(str(obj(initial,"videoDetails"),"channelId").equals(room),"YOUTUBE_CHANNEL_IDENTITY");
        JsonObject data=player(video,html), details=obj(data,"videoDetails");
        require(str(details,"videoId").equals(video),"YOUTUBE_ROOM_IDENTITY");
        JsonObject micro=obj(obj(data,"microformat"),"playerMicroformatRenderer");
        require(str(obj(data,"playabilityStatus"),"status").equals("OK") && !truth(details,"isPrivate")
                && (truth(details,"isLive") || truth(obj(micro,"liveBroadcastDetails"),"isLiveNow")),"YOUTUBE_NOT_PUBLIC_LIVE");
        JsonObject streaming=obj(data,"streamingData");
        List<Stream> streams=new ArrayList<>();
        for(String key:List.of("hlsManifestUrl","dashManifestUrl")) {
            String address=str(streaming,key);
            if(host(address,"googlevideo.com")) streams.add(new Stream(address,key));
        }
        for(JsonElement raw:arr(streaming,"formats")) {
            JsonObject format=raw.getAsJsonObject();
            String address=str(format,"url");
            if(host(address,"googlevideo.com")) streams.add(new Stream(address,str(format,"qualityLabel")));
        }
        return playable(streams,headers());
    }
}
