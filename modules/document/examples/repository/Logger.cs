// Synthetic C# source for file/line collection; no C# semantic analysis is implied.
public static class Logger {
    public static int MinimumLevel = 2;
    public static bool IsEnabled(int level) => level >= MinimumLevel;
    public static void Log(int level, string message) {
        if (!IsEnabled(level)) return;
        System.Console.WriteLine(message);
    }
}
