/* Asks the awake engine for an answer and exits with 100 and more. Any other exit has the launcher answer the slow way. */
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

#define NO_ANSWER 99
#define NOT_WRITTEN 101
#define READY_MS 200
#define ANSWER_MS 20000
#define LARGEST (4u << 20)

static const char *PASSED[] = {"HOME", "TMPDIR", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_SESSION_ID", "MAC_GEEK_DATA", "MAC_GEEK_TRASH", "MAC_GEEK_APPLICATIONS", "MAC_GEEK_CACHE", "MAC_GEEK_XCODE_SELECT", "MAC_GEEK_LEARN", "MAC_GEEK_PACKS", NULL};

static uint64_t name_of(const char *text) {
   uint64_t mixed = 1469598103934665603ULL;
   for (; *text; text++) mixed = (mixed ^ (unsigned char)*text) * 1099511628211ULL;
   return mixed;
}

static int take(int line, void *into, size_t size, int patience) {
   unsigned char *place = into;
   while (size > 0) {
      struct pollfd waiting = {line, POLLIN, 0};
      int ready = poll(&waiting, 1, patience);
      if (ready < 0 && errno == EINTR) continue;
      if (ready <= 0) return 0;
      ssize_t got = read(line, place, size);
      if (got <= 0) return 0;
      place += got;
      size -= (size_t)got;
   }
   return 1;
}

static int give(int line, const void *from, size_t size) {
   const unsigned char *place = from;
   while (size > 0) {
      ssize_t sent = write(line, place, size);
      if (sent <= 0) return 0;
      place += sent;
      size -= (size_t)sent;
   }
   return 1;
}

int main(int count, char **words) {
   if (count < 5) return NO_ANSWER;

   struct sockaddr_un address = {.sun_family = AF_UNIX};
   int length = snprintf(address.sun_path, sizeof address.sun_path, "%s/engine-%016llx", words[1], (unsigned long long)name_of(words[2]));
   if (length < 0 || (size_t)length >= sizeof address.sun_path) return NO_ANSWER;

   int line = socket(AF_UNIX, SOCK_STREAM, 0), on = 1;
   struct timeval limit = {1, 0};
   setsockopt(line, SOL_SOCKET, SO_NOSIGPIPE, &on, sizeof on);
   setsockopt(line, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof limit);
   if (connect(line, (struct sockaddr *)&address, sizeof address) != 0) return NO_ANSWER;

   uid_t user;
   gid_t group;
   if (getpeereid(line, &user, &group) != 0 || user != getuid()) return NO_ANSWER;

   size_t size = strlen(words[3]) + 2;
   for (const char **name = PASSED; *name; name++) if (getenv(*name)) size += strlen(*name) + strlen(getenv(*name)) + 2;
   for (int at = 4; at < count; at++) size += strlen(words[at]) + 1;
   if (size > LARGEST) return NO_ANSWER;

   char *request = malloc(size), *end = request;
   if (!request) return NO_ANSWER;
   end = stpcpy(end, words[3]) + 1;
   for (const char **name = PASSED; *name; name++) if (getenv(*name)) end = stpcpy(stpcpy(stpcpy(end, *name), "="), getenv(*name)) + 1;
   *end++ = 0;
   for (int at = 4; at < count; at++) end = stpcpy(end, words[at]) + 1;

   uint32_t announced = (uint32_t)size;
   unsigned char ready;
   if (!give(line, &announced, sizeof announced) || !give(line, request, size)) return NO_ANSWER;
   if (!take(line, &ready, 1, READY_MS) || ready != 'A') return NO_ANSWER;

   struct { uint32_t code, size; } head;
   if (!take(line, &head, sizeof head, ANSWER_MS) || head.size == 0 || head.size > LARGEST) return NO_ANSWER;
   char *answer = malloc(head.size);
   if (!answer || !take(line, answer, head.size, 1000)) return NO_ANSWER;

   return give(STDOUT_FILENO, answer, head.size) ? (int)head.code : NOT_WRITTEN;
}
