package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class BigoProvider extends PureSupport {
    private static final String API="https://ta.bigo.tv/official_website";
    private volatile List<Room> snapshot;
    public String id() { return "bigo"; }
    public String name() { return "Bigo Live"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Origin","https://www.bigo.tv","Referer","https://www.bigo.tv/"); }
    protected List<Category> fetchCategories() { return List.of(new Category("public","公开推荐")); }
    public synchronized Page rooms(String category,int page) throws Exception {
        page(page);
        require(category.isEmpty() || category.equals("public"),"INVALID_CATEGORY");
        if(page==1 || snapshot==null) {
            JsonObject root=get(API+"/OInterfaceWeb/vedioList/72?tabType=00&fetchNum=10&lang=en&countryCode=US");
            JsonObject envelope=obj(root,"data");
            require(root.has("code") && num(root,"code")==0 && str(envelope,"resCode").equals("0")
                    && envelope.has("data"),"BIGO_DIRECTORY_SCHEMA");
            List<Room> rooms=new ArrayList<>();
            for(JsonElement raw:arr(envelope,"data")) {
                JsonObject row=raw.getAsJsonObject();
                if(num(row,"is_locked")!=0) continue;
                rooms.add(new Room(id(),requiredText(row,"bigo_id"),str(row,"room_topic"),str(row,"cover_m"),str(row,"nick_name")));
            }
            snapshot=List.copyOf(rooms);
        }
        int start=Math.min(snapshot.size(),(page-1)*30),end=Math.min(snapshot.size(),start+30);
        return new Page(snapshot.subList(start,end),end<snapshot.size());
    }
    static String tokenData(String timestamp,byte[] salt,String nonce) throws Exception {
        require(timestamp.matches("[0-9]{1,20}") && salt.length==8 && nonce.matches("[a-f0-9]{32}"),"BIGO_TOKEN_INPUT");
        byte[] password="undefinedval0x01".getBytes(StandardCharsets.UTF_8),previous=new byte[0];
        ByteArrayOutputStream derived=new ByteArrayOutputStream();
        MessageDigest md5=MessageDigest.getInstance("MD5");
        while(derived.size()<48) {
            md5.update(previous);md5.update(password);previous=md5.digest(salt);derived.write(previous);
        }
        byte[] keys=derived.toByteArray();
        Cipher cipher=Cipher.getInstance("AES/CBC/PKCS5Padding");
        cipher.init(Cipher.ENCRYPT_MODE,new SecretKeySpec(Arrays.copyOfRange(keys,0,32),"AES"),
                new IvParameterSpec(Arrays.copyOfRange(keys,32,48)));
        JsonObject payload=new JsonObject();
        payload.addProperty("dr",nonce);payload.addProperty("business","bigolive-video");payload.addProperty("scene","");
        payload.addProperty("at_time",timestamp);payload.addProperty("ver","2.0");
        ByteArrayOutputStream output=new ByteArrayOutputStream();
        output.write("Salted__".getBytes(StandardCharsets.US_ASCII));output.write(salt);
        output.write(cipher.doFinal(payload.toString().getBytes(StandardCharsets.UTF_8)));
        return Base64.getEncoder().encodeToString(output.toByteArray());
    }
    private JsonObject jsonp(String path,Map<String,String> params) throws Exception {
        String callback="jsonp"+UUID.randomUUID().toString().replace("-","");
        Map<String,String> query=new HashMap<>(params);query.put("callback",callback);
        String raw=read(url("https://sec.bigo.sg/v1/webjs/"+path,query)).trim();
        require(raw.startsWith(callback+"(") && raw.endsWith(");"),"BIGO_JSONP");
        return object(raw.substring(callback.length()+1,raw.length()-2));
    }
    public Play play(String room) throws Exception {
        require(room.matches("[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}"),"INVALID_ROOM_ID");
        String timestamp=requiredText(jsonp("t",Map.of()),"time");
        byte[] salt=new byte[8];new SecureRandom().nextBytes(salt);
        String data=tokenData(timestamp,salt,UUID.randomUUID().toString().replace("-",""));
        String token=requiredText(jsonp("status",Map.of("data",data)),"token");
        JsonObject root=form(url(API+"/studio/getInternalStudioInfo",Map.of("siteId",room,"verify","","token",token)),Map.of());
        JsonObject live=obj(root,"data");
        require(root.has("code") && num(root,"code")==0 && str(live,"clientBigoId").equals(room),"BIGO_ROOM_IDENTITY");
        require(live.has("needLogin") && !truth(live,"needLogin") && !truth(live,"passRoom")
                && !str(live,"isPaidShow").equals("1") && num(live,"alive")==1,"BIGO_NOT_PUBLIC_LIVE");
        String master=requiredText(live,"hls_src");
        require(okhttp3.HttpUrl.parse(master)!=null && master.startsWith("https://"),"BIGO_MEDIA_SCHEMA");
        LiveMediaLease lease=new LiveMediaLease(id()+"/"+room,headers());
        try{return playable(List.of(new Stream(lease.relay(master),"HLS")),headers());}
        catch(Exception error){lease.close();throw error;}
    }
}
