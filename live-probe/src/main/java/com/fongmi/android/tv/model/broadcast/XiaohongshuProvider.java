package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class XiaohongshuProvider extends DirectRoomProvider {
    public String id() { return "xiaohongshu"; }
    public String name() { return "小红书"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent","Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/87.0.4280.141 Mobile Safari/537.36",
                "Referer","https://www.xiaohongshu.com/");
    }
    static String hydration(String source) {
        StringBuilder out=new StringBuilder();
        boolean quoted=false,escape=false;
        for(int i=0;i<source.length();i++) {
            char c=source.charAt(i);
            if(quoted) {
                out.append(c);
                if(escape) escape=false;
                else if(c=='\\') escape=true;
                else if(c=='"') quoted=false;
            } else if(c=='"') { quoted=true;out.append(c); }
            else if(source.startsWith("undefined",i)) {out.append("null");i+=8;}
            else out.append(c);
        }
        return out.toString();
    }
    public Play play(String room) throws Exception {
        require(room.matches("[1-9][0-9]{0,19}"),"INVALID_ROOM_ID");
        String html=read("https://www.xiaohongshu.com/livestream/"+room);
        String raw=objectAfter(html,"window.__INITIAL_STATE__=");
        JsonObject state=obj(object(hydration(raw)),"liveStream");
        require(str(state,"pageStatus").equals("success") && str(state,"liveStatus").equals("success"),"XHS_NOT_LIVE");
        JsonObject data=obj(obj(state,"roomData"),"roomInfo");
        require(str(data,"roomId").equals(room),"XHS_ROOM_IDENTITY");
        require(num(data,"status")==2 && data.has("monetizeType") && num(data,"monetizeType")==0
                && data.has("joinLimitTypes") && data.get("joinLimitTypes").isJsonArray(),"XHS_NOT_PUBLIC_LIVE");
        for(JsonElement limit:arr(data,"joinLimitTypes")) require(limit.getAsInt()==0,"XHS_RESTRICTED");
        JsonObject config=object(requiredText(data,"pullConfig"));
        List<Stream> streams=new ArrayList<>();
        for(String codec:List.of("h264","h265")) for(JsonElement rawStream:arr(config,codec)) {
            JsonObject row=rawStream.getAsJsonObject();
            String address=str(row,"master_url");
            okhttp3.HttpUrl parsed=okhttp3.HttpUrl.parse(address);
            require(parsed!=null && host(address,"xhscdn.com") && Set.of("/live/"+room+".m3u8","/live/"+room+".flv")
                    .contains(parsed.encodedPath()),"XHS_MEDIA_IDENTITY");
            streams.add(new Stream(address,codec+" "+requiredText(row,"quality_type_name")));
        }
        return playable(streams,headers());
    }
}
