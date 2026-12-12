package com.github.catvod.utils;
final class Task {
    private static final java.util.concurrent.ScheduledExecutorService SCHEDULER =
            java.util.concurrent.Executors.newScheduledThreadPool(2, task -> {
                Thread thread = new Thread(task, "live-probe-timeout");
                thread.setDaemon(true); return thread;
            });
    static java.util.concurrent.ScheduledExecutorService scheduler() { return SCHEDULER; }
}
