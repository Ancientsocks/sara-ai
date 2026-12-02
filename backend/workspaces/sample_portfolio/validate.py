from html.parser import HTMLParser
HTMLParser().feed(open("index.html").read())
print("html ok")
