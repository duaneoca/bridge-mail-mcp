import Darwin
import Foundation

/// This user's home folder, from the user database.
///
/// Not `homeDirectoryForCurrentUser`, which follows the inherited
/// `CFFIXED_USER_HOME`: one variable could then pick which settings file
/// Pause writes and which plist the Remote access switch loads.
public enum UserHome {
    /// The home folder, or the system's answer if the user database has none.
    public static var path: String {
        if let entry = getpwuid(getuid()), let directory = entry.pointee.pw_dir {
            let path = String(cString: directory)
            if path.hasPrefix("/") { return path }
        }
        return NSHomeDirectoryForUser(NSUserName())
            ?? FileManager.default.homeDirectoryForCurrentUser.path
    }
}
