#if the url has a name update/create the Funtions model
from django.urls import get_resolver,  URLPattern, reverse
from help.models import Function,HelpPage

def process_urls(app=None,namespace=None):
    '''Process the urls to build menu and security model'''
    #usage
    #called from project level urls.py

    url_patterns = get_resolver(app).url_patterns
    try:
        markdown_content = HelpPage.objects.first()
    except:
        #prevent failure when migrating
        return

    for pattern in url_patterns:
        if type(pattern) is URLPattern:
            if pattern.name:
                name = pattern.name
                try:
                    func_obj,created = Function.objects.update_or_create(name=name, namespace=namespace)
                    func_obj.namespace = namespace
                    help_obj,created = HelpPage.objects.update_or_create(help_ref=name, namespace=namespace)
                except:
                    pass
                try:
                    #can be added to a menu
                    target = reverse(f'{namespace}:{pattern.name}')
                    menu_candidate = True
                    func_obj.target=target
                    func_obj.menu_candidate=menu_candidate
                    func_obj.save()
                except:
                    #target needs a PK value
                    #not a candidate for menu
                    pass


#Create an extension for markdown
#this example process the tree and adds a class value
#not used in this app

#usage: md = markdown.Markdown(extensions=["extra","toc","codehilite",AddClassExtension()])
from markdown import Extension
from markdown.treeprocessors import Treeprocessor

class CustomAddClassPreprocessor(Treeprocessor):
    #process the MD tree and add a class
    def run(self, root):
        for child in root:
            child.set("class", "mdx") #set the class attribute

class AddClassExtension(Extension):
    def extendMarkdown(self, md):
        # Register instance of 'mypattern' with a priority of 175
        md.treeprocessors.register(CustomAddClassPreprocessor(md), 'AddClass', 175)
