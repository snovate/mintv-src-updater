package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import fi.iki.elonen.NanoHTTPD;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import okhttp3.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/**
 * Caller-owned live HLS relay. Websocket seats and media cookies have the same
 * lifetime as this relay; no state enters the VOD proxy or account cookie jar.
 */
final class LiveMediaLease implements AutoCloseable {
    private static final Set<LiveMediaLease> ACTIVE=ConcurrentHashMap.newKeySet();
    private static final ScheduledExecutorService CLOCK=Executors.newSingleThreadScheduledExecutor(r->{
        Thread t=new Thread(r,"live-media-leases");t.setDaemon(true);return t;
    });
    private static final OkHttpClient HTTP=new OkHttpClient.Builder().connectTimeout(8,TimeUnit.SECONDS)
            .readTimeout(15,TimeUnit.SECONDS).callTimeout(25,TimeUnit.SECONDS)
            .followRedirects(false).pingInterval(15,TimeUnit.SECONDS).build();
    private final Map<String,String> headers;
    private final AtomicBoolean closed=new AtomicBoolean();
    private final CompletableFuture<JsonObject> grant=new CompletableFuture<>();
    private final Set<Call> calls=ConcurrentHashMap.newKeySet();
    private final Map<String,Target> targets=new ConcurrentHashMap<>();
    private record Target(HttpUrl url, Long seed) {}
    private final String secret=UUID.randomUUID().toString();
    private final Set<String> mediaHosts=ConcurrentHashMap.newKeySet();
    private volatile long touched=System.nanoTime();
    private volatile long heartbeatAt;
    private volatile int seatSeconds;
    private volatile WebSocket socket;
    private volatile NanoHTTPD relay;
    private ScheduledFuture<?> timer;
    private final String owner;
    private volatile boolean niconico;
    private volatile boolean hasSeat;
    private JsonObject pending;
    private volatile String cookie="";

    LiveMediaLease(String owner,Map<String,String> headers) {
        this.owner=owner;this.headers=Map.copyOf(headers);
        for(LiveMediaLease lease:List.copyOf(ACTIVE)) if(lease.owner.equals(owner)) lease.close();
        ACTIVE.add(this);
        timer=CLOCK.scheduleAtFixedRate(()->{
            if(System.nanoTime()-touched>TimeUnit.SECONDS.toNanos(90)) {close();return;}
            if(niconico && hasSeat && seatSeconds>0 && System.nanoTime()-heartbeatAt>TimeUnit.SECONDS.toNanos(seatSeconds)) {
                WebSocket current=socket;
                if(current!=null) current.send("{\"type\":\"keepSeat\"}");
                heartbeatAt=System.nanoTime();
            }
        },1,1,TimeUnit.SECONDS);
    }
    static void closeAll() { for(LiveMediaLease lease:List.copyOf(ACTIVE)) lease.close(); }
    static void closeOthers(String owner) {
        for(LiveMediaLease lease:List.copyOf(ACTIVE)) if(!lease.owner.equals(owner)) lease.close();
    }
    JsonObject openSocket(String endpoint,Map<String,String> socketHeaders,boolean nico) throws Exception {
        niconico=nico;
        Request.Builder request=new Request.Builder().url(endpoint);
        socketHeaders.forEach(request::header);
        socket=HTTP.newWebSocket(request.build(),new WebSocketListener() {
            @Override public void onOpen(WebSocket ws,Response response) {
                if(closed.get()) {ws.cancel();return;}
                if(nico) ws.send("{\"type\":\"startWatching\",\"data\":{\"stream\":{\"quality\":\"abr\",\"protocol\":\"hls\","
                        +"\"latency\":\"high\",\"chasePlay\":false},\"room\":{\"protocol\":\"webSocket\",\"commentable\":false},\"reconnect\":false}}");
            }
            @Override public void onMessage(WebSocket ws,String text) {
                if(closed.get()) return;
                try {
                    if(text.length()>2*1024*1024) throw new IOException("LIVE_SOCKET_MESSAGE_LIMIT");
                    JsonObject message=JsonParser.parseString(text).getAsJsonObject();
                    if(nico) receiveNico(ws,message);
                    else {
                        String name=str(message,"name");
                        if(name.equals("connect_complete")) ws.send("{\"name\":\"get_hls_information\",\"arguments\":{},\"id\":1}");
                        if(name.equals("_response_") && num(message,"id")==1) grant.complete(message);
                        if(name.equals("control_disconnection")) fail("FC2_DISCONNECTED");
                    }
                } catch(Exception error) {fail("LIVE_SOCKET_SCHEMA");}
            }
            @Override public void onFailure(WebSocket ws,Throwable error,Response response) {fail("LIVE_SOCKET_FAILURE");}
            @Override public void onClosed(WebSocket ws,int code,String reason) {fail("LIVE_SOCKET_CLOSED");}
        });
        if(closed.get()) socket.cancel();
        try {return grant.get(20,TimeUnit.SECONDS);}
        catch(Exception error) {close();throw new IOException("LIVE_SOCKET_GRANT_FAILED",error);}
    }
    private synchronized void receiveNico(WebSocket ws,JsonObject message) throws Exception {
        String type=str(message,"type");JsonObject data=obj(message,"data");
        switch(type) {
            case "ping" -> {ws.send("{\"type\":\"pong\"}");if(hasSeat) ws.send("{\"type\":\"keepSeat\"}");}
            case "seat" -> {
                int seconds=num(data,"keepIntervalSec");
                if(seconds<1 || seconds>300) throw new IOException("NICO_SEAT_INTERVAL");
                seatSeconds=seconds;hasSeat=true;heartbeatAt=System.nanoTime();
                if(pending!=null) grant.complete(pending);
            }
            case "stream" -> {
                if(!str(data,"protocol").equals("hls")) throw new IOException("NICO_PROTOCOL");
                pending=data;
                if(hasSeat) grant.complete(data);
            }
            case "error","disconnect" -> fail("NICO_SESSION_ENDED");
        }
    }
    private void fail(String message) {grant.completeExceptionally(new IOException(message));close();}
    void cookie(String value) {cookie=value;}
    String relay(String master) throws Exception {
        HttpUrl parsed=HttpUrl.parse(master);
        if(parsed==null || !parsed.isHttps() || !parsed.username().isEmpty() || !parsed.password().isEmpty())
            throw new IOException("LIVE_MEDIA_URL");
        mediaHosts.add(parsed.host());
        relay=new NanoHTTPD("127.0.0.1",0) {
            @Override public Response serve(IHTTPSession session) {
                try {
                    if(closed.get() || !session.getUri().startsWith("/"+secret+"/"))
                        return newFixedLengthResponse(Response.Status.NOT_FOUND,"text/plain","");
                    String key=session.getUri().substring(secret.length()+2);
                    Target target=targets.get(key);
                    if(target==null) return newFixedLengthResponse(Response.Status.NOT_FOUND,"text/plain","");
                    touched=System.nanoTime();
                    Request.Builder request=new Request.Builder().url(target.url());
                    headers.forEach(request::header);
                    if(!cookie.isEmpty()) request.header("Cookie",cookie);
                    Call call=HTTP.newCall(request.build());calls.add(call);
                    byte[] bytes;
                    try(okhttp3.Response remote=call.execute()) {
                        if(!remote.isSuccessful() || remote.body()==null) throw new IOException("LIVE_MEDIA_HTTP");
                        bytes=BroadcastHttp.read(remote.body().byteStream(),16*1024*1024);
                    } finally {calls.remove(call);}
                    String mime;
                    String prefix=new String(bytes,0,Math.min(bytes.length,32),StandardCharsets.UTF_8).stripLeading();
                    if(prefix.startsWith("#EXTM3U")) {
                        String manifest=new String(bytes,StandardCharsets.UTF_8);
                        Long seed=bigoSeed(manifest,target.seed());
                        bytes=rewrite(manifest,target.url(),seed).getBytes(StandardCharsets.UTF_8);
                        mime="application/vnd.apple.mpegurl";
                    } else {
                        if(target.seed()!=null) bytes=transform(bytes,target.seed());
                        mime="application/octet-stream";
                    }
                    return newFixedLengthResponse(Response.Status.OK,mime,new ByteArrayInputStream(bytes),bytes.length);
                } catch(Exception error) {
                    return newFixedLengthResponse(Response.Status.SERVICE_UNAVAILABLE,"text/plain","LIVE_MEDIA_UNAVAILABLE");
                }
            }
        };
        relay.start(NanoHTTPD.SOCKET_READ_TIMEOUT,false);
        return local(parsed,null);
    }
    private String local(HttpUrl remote,Long seed) throws IOException {
        if(!remote.isHttps() || !remote.username().isEmpty() || !remote.password().isEmpty()
                || !mediaHosts.contains(remote.host())) throw new IOException("LIVE_MEDIA_ORIGIN_CHANGED");
        String key=digest(remote.toString()+"|"+seed)+(remote.encodedPath().endsWith(".m3u8")?".m3u8":".bin");
        targets.put(key,new Target(remote,seed));
        return "http://127.0.0.1:"+relay.getListeningPort()+"/"+secret+"/"+key;
    }
    private String rewrite(String manifest,HttpUrl base,Long seed) throws IOException {
        StringBuilder out=new StringBuilder();
        java.util.regex.Pattern uri=java.util.regex.Pattern.compile("URI=\"([^\"]+)\"");
        for(String raw:manifest.split("\\r?\\n")) {
            String line=raw.trim();
            if(line.startsWith("#EXT-X-BIGO-WEB-PROTECTION:")) continue;
            if(!line.isEmpty() && !line.startsWith("#")) {
                HttpUrl target=base.resolve(line);
                if(target==null) throw new IOException("LIVE_MANIFEST_URI");
                line=local(target,seed);
            } else {
                var match=uri.matcher(line);StringBuffer replaced=new StringBuffer();
                while(match.find()) {
                    HttpUrl target=base.resolve(match.group(1));
                    if(target==null) throw new IOException("LIVE_MANIFEST_URI");
                    match.appendReplacement(replaced,java.util.regex.Matcher.quoteReplacement("URI=\""+local(target,null)+"\""));
                }
                match.appendTail(replaced);line=replaced.toString();
            }
            out.append(line).append('\n');
        }
        return out.toString();
    }
    static Long bigoSeed(String manifest,Long inherited) throws IOException {
        var match=java.util.regex.Pattern.compile("(?m)^#EXT-X-BIGO-WEB-PROTECTION:SEED=([0-9]+)\\s*$").matcher(manifest);
        if(!match.find()) return inherited;
        long seed=Long.parseLong(match.group(1));
        if(seed<0 || seed>0xffffffffL) throw new IOException("BIGO_SEED");
        return seed;
    }
    static byte[] transform(byte[] source,long seed) throws IOException {
        if(source.length<376) throw new IOException("BIGO_SEGMENT_TRUNCATED");
        byte[] result=source.clone();
        for(int packet=0;packet<2;packet++) {
            long state=(seed^((packet+1)*2654435769L))&0xffffffffL;
            if(state==0) state=1831565813L;
            for(int offset=0;offset<16;offset++) {
                state=(state^((state<<13)&0xffffffffL))&0xffffffffL;
                state=(state^(state>>>17))&0xffffffffL;
                state=(state^((state<<5)&0xffffffffL))&0xffffffffL;
                int mask=(int)(state&255);if(mask==0) mask=165;
                result[packet*188+offset]^=(byte)mask;
            }
        }
        return result;
    }
    public void close() {
        if(!closed.compareAndSet(false,true)) return;
        grant.completeExceptionally(new IOException("LIVE_LEASE_CLOSED"));
        if(timer!=null) timer.cancel(false);
        if(socket!=null) socket.cancel();
        if(relay!=null) relay.stop();
        for(Call call:calls) call.cancel();
        targets.clear();cookie="";pending=null;ACTIVE.remove(this);
    }
}
