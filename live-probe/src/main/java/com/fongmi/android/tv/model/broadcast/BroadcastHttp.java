package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.TimeUnit;
import okhttp3.*;

/**
 * Isolated TV/platform-live transport: no VOD interceptors, queues or health scores.
 * Adapter algorithms are independently reimplemented from the GPL-3.0+ dart_simple_live
 * reference; see THIRD_PARTY_NOTICES.md. No Dart code/runtime is included.
 */
public final class BroadcastHttp {
    public static final String UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36";
    private static final OkHttpClient HTTP = new OkHttpClient.Builder()
            .connectionPool(new ConnectionPool(8,30,TimeUnit.SECONDS))
            .dispatcher(limitedDispatcher())
            .cookieJar(new CookieJar() {
                private final Map<String, List<Cookie>> cookies = new java.util.concurrent.ConcurrentHashMap<>();
                public void saveFromResponse(HttpUrl url, List<Cookie> incoming) {
                    cookies.compute(url.host(), (key, old) -> {
                        List<Cookie> next = new ArrayList<>(old == null ? List.of() : old);
                        for (Cookie cookie : incoming) {
                            next.removeIf(item->item.name().equals(cookie.name())
                                    &&item.domain().equals(cookie.domain())&&item.path().equals(cookie.path()));
                            next.add(cookie);
                        }
                        return next.stream().filter(cookie->cookie.expiresAt()>System.currentTimeMillis()).toList();
                    });
                }
                public List<Cookie> loadForRequest(HttpUrl url) {
                    List<Cookie> result = new ArrayList<>();
                    List<Cookie> values=cookies.get(url.host());
                    if(values!=null)for(Cookie cookie:values)
                        if(cookie.expiresAt()>System.currentTimeMillis()&&cookie.matches(url))result.add(cookie);
                    return result;
                }
            })
            .connectTimeout(5, TimeUnit.SECONDS).readTimeout(8, TimeUnit.SECONDS)
            .callTimeout(12, TimeUnit.SECONDS).build();
    private BroadcastHttp() {}
    private static Dispatcher limitedDispatcher(){
        Dispatcher dispatcher=new Dispatcher();
        dispatcher.setMaxRequests(8);dispatcher.setMaxRequestsPerHost(4);
        return dispatcher;
    }
    public static String text(String url, Map<String, String> headers) throws IOException {
        return execute(new Request.Builder().url(url), headers);
    }
    public static JsonObject json(String url, Map<String, String> headers) throws IOException {
        return parse(text(url, headers));
    }
    public static JsonObject post(String url, String body, Map<String, String> headers) throws IOException {
        return parse(execute(new Request.Builder().url(url).post(RequestBody.create(
                MediaType.parse("application/x-www-form-urlencoded"), body)), headers));
    }
    public static JsonObject postJson(String url, String body, Map<String, String> headers) throws IOException {
        return parse(execute(new Request.Builder().url(url).post(RequestBody.create(
                MediaType.parse("application/json; charset=utf-8"), body)), headers));
    }
    public static byte[] binary(String url, byte[] body) throws IOException {
        Request request = new Request.Builder().url(url).header("User-Agent", UA)
                .post(RequestBody.create(MediaType.parse("application/octet-stream"), body)).build();
        try (Response response = HTTP.newCall(request).execute()) {
            if (!response.isSuccessful() || response.body() == null) throw new IOException("HTTP_" + response.code());
            if (response.body().contentLength() > 1024 * 1024) throw new IOException("RESPONSE_TOO_LARGE");
            return read(response.body().byteStream(), 1024 * 1024);
        }
    }
    public static byte[] read(InputStream input, int limit) throws IOException {
        try (InputStream in = input; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] bytes = new byte[8192]; int count;
            while ((count = in.read(bytes)) != -1) {
                if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
                if (out.size() + count > limit) throw new IOException("RESPONSE_TOO_LARGE");
                out.write(bytes, 0, count);
            }
            return out.toByteArray();
        }
    }
    /** A bounded media probe checks transport only; it never claims semantic channel identity. */
    public static boolean probe(String url, Map<String, String> headers) throws IOException {
        return probe(url, headers, 0);
    }
    private static boolean probe(String url,Map<String,String> headers,int depth)throws IOException{
        if(depth>3)return false;
        Request.Builder builder = new Request.Builder().url(url).header("User-Agent", UA);
        headers.forEach(builder::header);
        builder.header("Range", "bytes=0-16383");
        Call call = HTTP.newCall(builder.build());
        com.github.catvod.utils.CallTimeout.trackCurrent(call);
        try (Response response = call.execute()) {
            if (!response.isSuccessful() || response.body() == null) return false;
            byte[] bytes=readPrefix(response.body().byteStream(),16384);
            if(bytes.length==0)return false;
            String prefix = new String(bytes, StandardCharsets.UTF_8).replace("\uFEFF","").trim();
            if (prefix.startsWith("#EXTM3U")) {
                for (String line : prefix.split("[\\r\\n]+")) if (!line.isBlank() && !line.startsWith("#")) {
                    HttpUrl child = response.request().url().resolve(line.trim());
                    if (child == null) return false;
                    return probe(child.toString(),headers,depth+1);
                }
                return false;
            }
            // A successful HTTP response may still be an HTML/JSON error page. Require a
            // recognizable transport-stream, fragmented-MP4, or AAC media prefix.
            return isMediaSegment(bytes);
        }
    }
    private static byte[] readPrefix(InputStream stream,int limit)throws IOException{
        try(InputStream input=stream;ByteArrayOutputStream output=new ByteArrayOutputStream()){
            byte[] buffer=new byte[2048];int count;
            while(output.size()<limit&&(count=input.read(buffer,0,Math.min(buffer.length,limit-output.size())))>0)
                output.write(buffer,0,count);
            return output.toByteArray();
        }
    }
    static boolean isMediaSegment(byte[] bytes){
        if(bytes.length>=13 && bytes[0]=='F' && bytes[1]=='L' && bytes[2]=='V' && bytes[3]==1
                && bytes[5]==0 && bytes[6]==0 && bytes[7]==0 && bytes[8]==9) return true;
        if(bytes.length>=376&&bytes[0]==0x47&&bytes[188]==0x47)return true;
        if(bytes.length>=8){
            String box=new String(bytes,4,4,StandardCharsets.US_ASCII);
            if(box.equals("ftyp")||box.equals("styp")||box.equals("moof")||box.equals("mdat"))return true;
        }
        int offset=bytes.length>3&&bytes[0]=='I'&&bytes[1]=='D'&&bytes[2]=='3'?10:0;
        return bytes.length>offset+1&&(bytes[offset]&0xff)==0xff&&((bytes[offset+1]&0xf6)==0xf0);
    }
    private static String execute(Request.Builder builder, Map<String, String> headers) throws IOException {
        if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
        builder.url(LivePlatformEnvironment.address(builder.build().url().toString()));
        builder.header("User-Agent", UA);
        headers.forEach(builder::header);
        Call call = HTTP.newCall(builder.build());
        com.github.catvod.utils.CallTimeout.trackCurrent(call);
        try (Response response = call.execute()) {
            if (!response.isSuccessful() || response.body() == null) throw new IOException("HTTP_" + response.code());
            try (InputStream in = response.body().byteStream(); ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buf = new byte[8192]; int size;
                while ((size = in.read(buf)) != -1) {
                    if (Thread.currentThread().isInterrupted()) { call.cancel(); throw new InterruptedIOException(); }
                    if (out.size() + size > 6 * 1024 * 1024) throw new IOException("RESPONSE_TOO_LARGE");
                    out.write(buf, 0, size);
                }
                return out.toString(StandardCharsets.UTF_8.name());
            }
        }
    }
    private static JsonObject parse(String text) throws IOException {
        try { return JsonParser.parseString(text).getAsJsonObject(); }
        catch (RuntimeException e) { throw new IOException("INVALID_JSON", e); }
    }
    public static String str(JsonObject value, String key) {
        JsonElement item = value.get(key);
        return item != null && item.isJsonPrimitive() ? item.getAsString() : "";
    }
    public static int num(JsonObject value, String key) {
        try { return value.get(key).getAsInt(); } catch (RuntimeException e) { return 0; }
    }
    public static JsonObject obj(JsonObject value, String key) {
        return value.has(key) && value.get(key).isJsonObject() ? value.getAsJsonObject(key) : new JsonObject();
    }
    public static JsonArray arr(JsonObject value, String key) {
        return value.has(key) && value.get(key).isJsonArray() ? value.getAsJsonArray(key) : new JsonArray();
    }
    public static String url(String base, Map<String, String> params) {
        HttpUrl.Builder builder = Objects.requireNonNull(HttpUrl.parse(base)).newBuilder();
        params.forEach(builder::addQueryParameter); return builder.build().toString();
    }
    public static String digest(String value) {
        try {
            byte[] hash = java.security.MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
            StringBuilder s = new StringBuilder(); for (byte b : hash) s.append(String.format(Locale.ROOT, "%02x", b));
            return s.toString();
        } catch (Exception e) { throw new IllegalStateException(e); }
    }
    public static String objectAfter(String html, String marker) throws IOException {
        int at = html.indexOf(marker);
        if (at < 0) throw new IOException("PAGE_SCHEMA_CHANGED");
        int start = html.indexOf('{', at + marker.length()), depth = 0;
        char quote = 0; boolean escape = false;
        for (int i = start; start >= 0 && i < html.length(); i++) {
            char c = html.charAt(i);
            if (escape) { escape = false; continue; }
            if (quote != 0) { if (c == '\\') escape = true; else if (c == quote) quote = 0; continue; }
            if (c == '"' || c == '\'') { quote = c; continue; }
            if (c == '{') depth++;
            if (c == '}' && --depth == 0) return html.substring(start, i + 1);
        }
        throw new IOException("PAGE_SCHEMA_CHANGED");
    }
}
