package com.fongmi.android.tv.model.broadcast;
/** Server reports accept only structured codes, never adapter messages or credentials. */
final class BroadcastTrace {
    static long now() { return System.nanoTime() / 1000000; }
    static void log(String module, String phase, String key, long start, int count, String outcome) {}
}
